#!/usr/bin/env python3
"""Availability-driven HoloWire registry.

Probes configured live serving sources and emits /v1/models + manifest from
whatever actually answers. Nothing is listed unless its probe passes. Source
list comes from /etc/holowire/sources.json when present (or HOLOWIRE_SOURCES).
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json, os, time, urllib.request, urllib.error, hashlib, socket, pathlib, sys, base64, re, copy, urllib.parse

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
                        "domain": "chat",
                        "specialist_domain": f"specialist:{cat}",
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
    # NVIDIA Nemotron family: live Hugging Face router discovery + local Decision-8B probe
    try:
        try:
            import holowire_nvidia
        except Exception:
            sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
            import holowire_nvidia
        nv_models = holowire_nvidia.discover_models()
        probes.append({"source": holowire_nvidia.ROUTER_MODELS_URL, "live": bool(nv_models), "kinds": ["nvidia-family"], "count": len(nv_models), "error": holowire_nvidia._CACHE.get("error")})
        for lane in holowire_nvidia.lanes_for_models():
            add({
                "id": lane["lane_id"], "holoio_id": lane["lane_id"], "model": lane["base_model"], "object": "model",
                "owned_by": "nvidia", "domain": "chat", "category": lane["category"],
                "endpoint": lane["endpoint"], "model_sha": None, "context_len": lane.get("context_length"),
                "specialists": [lane["category"]], "providers": lane.get("providers"),
                "lane_base": lane["base_model"], "lane_kind": "router-prompt-lane",
                "capabilities": {"chat": True},
                "listed": True, "canonical": False, "served": True, "self_run": False,
                "source_url": "https://huggingface.co/" + lane["base_model"],
                "listed_reason": "NVIDIA dynamic hfindex specialist lane matrix (prompt-routed capability lane)",
                "note": "NVIDIA " + lane["base_model"] + " -> " + lane["category"] + " lane",
            }, replica="https://router.huggingface.co")
        for m in nv_models:
            add({
                "id": m["id"], "holoio_id": m["id"], "model": m["id"], "object": "model",
                "owned_by": "nvidia", "domain": "chat", "endpoint": "https://router.huggingface.co/v1/chat/completions",
                "model_sha": None, "context_len": m.get("context_length"),
                "capabilities": {"tools": m.get("supports_tools"), "structured_output": m.get("supports_structured_output")},
                "specialists": m.get("specialists"), "providers": m.get("providers"),
                "listed": True, "canonical": False, "served": True, "self_run": False,
                "source_url": m.get("source_url"),
                "listed_reason": m.get("listed_reason"),
                "note": "NVIDIA " + m["id"] + " served via Hugging Face router live providers " + ",".join(m.get("providers") or []),
            }, replica="https://router.huggingface.co")
    except Exception as e:
        probes.append({"source": "nvidia-family", "live": False, "kinds": [], "error": type(e).__name__ + ": " + str(e)[:120]})
    try:
        dreq = urllib.request.Request("http://127.0.0.1:17427/holoio/v1/decision/health", headers={"User-Agent": "holowire-registry/2"})
        dh = json.loads(urllib.request.urlopen(dreq, timeout=6.0).read())
        if dh.get("ok"):
            art = dh.get("artifact") or {}
            add({
                "id": "nvidia/NVIDIA-Nemotron-3.5-Decision-8B", "holoio_id": "nvidia/NVIDIA-Nemotron-3.5-Decision-8B",
                "model": "nvidia/NVIDIA-Nemotron-3.5-Decision-8B", "object": "model", "owned_by": "nvidia",
                "domain": "decision", "endpoint": "/holoio/v1/decision",
                "model_sha": art.get("gguf_sha256"), "params": "8.49B", "quant": "Q5_K_M",
                "specialists": dh.get("specialists") or ["decision-router"],
                "listed": True, "canonical": False, "served": True, "self_run": True,
                "listed_reason": "live local holoio-decision System One probe passed",
                "note": "NVIDIA-Nemotron-3.5-Decision-8B GGUF via llama.cpp System One API; bidirectional decision scorer, not chat",
            }, replica="tcp://127.0.0.1:17427")
            probes.append({"source": "http://127.0.0.1:17427/holoio/v1/decision/health", "live": True, "kinds": ["decision"]})
            for role in dh.get("specialists") or []:
                add({
                    "id": "nemotron-3.5-decision-8b/" + role, "holoio_id": "nemotron-3.5-decision-8b/" + role,
                    "model": "nvidia/NVIDIA-Nemotron-3.5-Decision-8B", "object": "model", "owned_by": "nvidia",
                    "domain": "specialist:" + role, "category": role, "endpoint": "/holoio/v1/decision",
                    "model_sha": art.get("gguf_sha256"), "params": "8.49B",
                    "specialists": [role], "lane_kind": "decision-systemone",
                    "listed": True, "canonical": False, "served": True, "self_run": True,
                    "listed_reason": "local NVIDIA-Nemotron-3.5-Decision-8B System One lane",
                    "note": "Decision-8B " + role + " lane via signed /holoio/v1/decision (not chat completions)",
                }, replica="tcp://127.0.0.1:17427")
        else:
            probes.append({"source": "http://127.0.0.1:17427/holoio/v1/decision/health", "live": False, "kinds": ["decision"]})
    except Exception as e:
        probes.append({"source": "http://127.0.0.1:17427/holoio/v1/decision/health", "live": False, "kinds": ["decision"], "error": type(e).__name__})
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
                     "listed": True, "canonical": False, "available": True, "self_run": bool(e.get("self_run")),
                     "manifest_slot": SLOT, "f": "holo-f/1",
                     "specialists": e.get("specialists"), "providers": e.get("providers"),
                     "context_length": e.get("context_len"), "source_url": e.get("source_url"),
                     "lane_kind": e.get("lane_kind"), "lane_base": e.get("lane_base"),
                     "params": e.get("params")})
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
                "global": RateScope(bump_bps=150, half_life_seconds=180, ceiling_bps=15000),
                "base": RateScope(bump_bps=400, half_life_seconds=120, ceiling_bps=20000),
                "variant": RateScope(bump_bps=1000, half_life_seconds=60, ceiling_bps=30000),
                "node": RateScope(bump_bps=2500, half_life_seconds=30, ceiling_bps=50000),
            },
        )
        per_model = {}
        for m, info in sorted(models.items()):
            evs = {"global": events["global"][-200:], "base": info["events"][-200:], "variant": info["events"][-200:], "node": info["events"][-200:]}
            tr = pricing_trace(profile, profile.base_micro_usd, evs, now)
            per_model[m] = {"model": m, "paid_events": len(info["events"]), "effective_price_micro_usd": tr["price_micro_usd"],
                            "credits_equiv": micro_usd_to_credits_str(tr["price_micro_usd"]),
                            "surges_bps": {k: v["surge_bps"] for k, v in tr["scopes"].items()}}
        # Include every live graph-listed model in quotes (no model-specific events -> global/base profile only).
        try:
            man = fetch("https://rpc.holosol.xyz/v1/models", timeout=4.0)
            for entry in (man.get("data") or []):
                mid = entry.get("id") if isinstance(entry, dict) else None
                if not mid or mid in per_model:
                    continue
                evs = {"global": events["global"][-200:], "base": [], "variant": [], "node": []}
                tr = pricing_trace(profile, profile.base_micro_usd, evs, now)
                per_model[mid] = {"model": mid, "paid_events": 0, "effective_price_micro_usd": tr["price_micro_usd"],
                                  "credits_equiv": micro_usd_to_credits_str(tr["price_micro_usd"]),
                                  "surges_bps": {k: v["surge_bps"] for k, v in tr["scopes"].items()}, "profile": "global_only_no_model_events"}
        except Exception:
            pass
        fallback_evs = {k: events[k][-200:] for k in ("global", "base", "variant", "node")}
        trf = pricing_trace(profile, profile.base_micro_usd, fallback_evs, now)
        return {"service": "holoio-pricing/1", "mode": "scoped_bonding_curve", "deterministic": "Q32 integer micro-USD",
                "scope_rates": {"global": {"bump_bps": 150, "half_life_s": 180, "ceiling_bps": 15000},
                                "base": {"bump_bps": 400, "half_life_s": 120, "ceiling_bps": 20000},
                                "variant": {"bump_bps": 1000, "half_life_s": 60, "ceiling_bps": 30000},
                                "node": {"bump_bps": 2500, "half_life_s": 30, "ceiling_bps": 50000}},
                "base_micro_usd": 100, "floor_micro_usd": 2, "ceiling_micro_usd": 5000,
                "micro_usd_per_credit": 50, "paid_obligation_events": len(obs), "models": per_model,
                "fallback_effective_price_micro_usd": trf["price_micro_usd"],
                "fallback_credits_equiv": micro_usd_to_credits_str(trf["price_micro_usd"]),
                "fallback_surges_bps": {k: v["surge_bps"] for k, v in trf["scopes"].items()},
                "credit_rule": "chargeCredits = max(1, floor((effective_price_micro_usd + 25) / 50)) (half-up nearest whole credit; 1 credit = 50 micro-USD)",
                "live_billing": "all paid aichat chat paths derive chargeCredits from this live scoped bonding-curve quote; HoloSol ChatBilling consumes costCredits and paid obligations feed the curve; exact quote micro-USD exposed in response headers",
                "generated_unix": now}
    except Exception as e:
        return {"service": "holoio-pricing/1", "error": type(e).__name__ + ": " + str(e)[:200], "paid_obligation_events": len(obs), "generated_unix": now}


CAIRN_STORE = pathlib.Path("/var/lib/holowire/cairns.json")
CAIRN_STAKE_TIER_FILE = pathlib.Path("/etc/holowire/stake_tier.json")

def _cairn_policy():
    tier = {"enabled": False, "token": "HOLOIO", "reason": "HOLOIO coin not launched; stake-only tier interface configured; no proof-of-work fallback"}
    try:
        if CAIRN_STAKE_TIER_FILE.exists():
            d = json.loads(CAIRN_STAKE_TIER_FILE.read_text())
            if isinstance(d, dict):
                tier.update(d)
    except Exception:
        pass
    return {"schema": "holoio/cairn-policy/1", "accepted_schema": "holo/cairn/1", "legacy_qwg_pow_path": "disabled",
            "pow_bits_required": 0, "transport_neutral": True, "sybil_resistance": "holoio-stake-only",
            "stake_tier": tier, "mining": False, "canonical": False}


def _cairns_load():
    try:
        if CAIRN_STORE.exists():
            d = json.loads(CAIRN_STORE.read_text())
            if isinstance(d, dict) and isinstance(d.get("posts"), dict):
                return d
    except Exception:
        pass
    return {"schema": "holoio/cairn-store/1", "posts": {}, "order": []}


def _cairns_save(d):
    try:
        CAIRN_STORE.parent.mkdir(parents=True, exist_ok=True)
        tmp = CAIRN_STORE.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=1, sort_keys=True))
        tmp.replace(CAIRN_STORE)
    except Exception:
        pass


CAIRN_VERIFIERS_FILE = pathlib.Path("/etc/holowire/verifiers.json")

def _verifier_pool():
    path = CAIRN_VERIFIERS_FILE
    keys = []
    try:
        if path.exists():
            d = json.loads(path.read_text())
            if isinstance(d, dict):
                d = d.get("verifiers") or d.get("keys") or []
            if isinstance(d, list):
                for x in d:
                    if isinstance(x, str):
                        k = x
                    elif isinstance(x, dict):
                        k = x.get("key") or x.get("public_key_hex") or ""
                    else:
                        continue
                    k = str(k).strip().lower()
                    if len(k) == 64 and all(ch in "0123456789abcdef" for ch in k) and k not in keys:
                        keys.append(k)
    except Exception:
        pass
    return sorted(keys)

def _assign_verifier(task, result_hash, slot, excluded):
    pool = [k for k in _verifier_pool() if k not in excluded]
    if not pool:
        return None, {"rule": "f_assign", "eligible_pool": [], "reason": "no eligible verifier in configured pool"}
    seed = hashlib.sha256(f"holoio/f-assign/1|{int(slot)}|{task}|{result_hash}".encode()).hexdigest()
    idx = int(seed, 16) % len(pool)
    return pool[idx], {"rule": "f_assign=sha256('holoio/f-assign/1|slot|task|result_hash') mod len(eligible_pool)",
                       "seed_sha256": seed, "eligible_pool": pool, "slot": int(slot),
                       "excluded": sorted(excluded), "pool_size": len(pool), "index": idx}


def _cairn_derive(store):
    try:
        from swarm import holo_cairn as hc
    except Exception:
        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent / "swarm"))
        import holo_cairn as hc
    tasks = {}
    posts = store.get("posts", {})
    ordered = [posts[h] for h in store.get("order", []) if h in posts]
    task_records = {}
    for rec in ordered:
        c = rec.get("cairn") or {}
        task = c.get("task") or "unknown"
        t = tasks.setdefault(task, {"task": task, "claims": 0, "results": 0, "verifies": 0, "retracts": 0,
                                    "handoffs": 0, "bonds": 0, "verifiers": [], "authors": [], "latest_slot": 0,
                                    "status": "open", "canonical": False, "posts": []})
        kind = c.get("kind") or rec.get("kind") or "unknown"
        if kind == "claim": t["claims"] += 1
        elif kind == "result": t["results"] += 1
        elif kind == "verify":
            t["verifies"] += 1
            a = rec.get("author")
            if a and a not in t["verifiers"]: t["verifiers"].append(a)
        elif kind == "retract": t["retracts"] += 1
        elif kind == "handoff": t["handoffs"] += 1
        elif kind == "bond": t["bonds"] += 1
        a = rec.get("author")
        if a and a not in t["authors"]: t["authors"].append(a)
        t["latest_slot"] = max(int(t["latest_slot"]), int(c.get("slot") or 0))
        t["posts"].append(rec.get("post_hash"))
        if c.get("schema") == "holo/cairn/1":
            task_records.setdefault(task, []).append((rec.get("cairn_hash") or rec.get("post_hash"), c))

    # Live CA5 flow: claim -> result -> f-assigned verifier verify -> trust/training; retract slash.
    trust = {"verifiers": {}, "workers": {}, "training_results": [], "events": [], "slashes": []}
    for task, t in tasks.items():
        recs = task_records.get(task, [])
        claims = [c for h, c in recs if c.get("kind") == "claim"]
        results = [c for h, c in recs if c.get("kind") == "result"]
        verifies = [(h, c) for h, c in recs if c.get("kind") == "verify"]
        retracts = [(h, c) for h, c in recs if c.get("kind") == "retract"]
        claim_authors = {c.get("key") for c in claims if c.get("key")}
        worker_keys = {c.get("key") for c in results if c.get("key")}
        excluded = set(claim_authors) | set(worker_keys)
        result_details = []
        assigned_verifiers = []
        accepted_all = []
        ignored_all = []
        trust_events = []
        slash_events = []
        for rc in results:
            rh = hc.cairn_hash(rc)
            worker = rc.get("key")
            assigned, assignment = _assign_verifier(task, rh, rc.get("slot") or 0, excluded)
            if assigned:
                assigned_verifiers.append(assigned)
            vlist = []
            for vh, vc in verifies:
                if vc.get("prev") != rh:
                    continue
                vkey = vc.get("key")
                score = vc.get("score")
                if isinstance(score, dict): score = score.get("value")
                band = vc.get("tolerance_band")
                if band is None: band = vc.get("tolerance")
                accepted = bool(assigned and vkey == assigned and vkey not in excluded)
                vrec = {"verify_hash": vh, "verifier": vkey, "score": score,
                        "eval_set_hash": vc.get("eval_set_hash") or vc.get("eval_set"),
                        "tolerance_band": band, "accepted": accepted}
                vlist.append(vrec)
                if accepted: accepted_all.append(vrec)
                else: ignored_all.append(vrec)
            retracted = any(rt.get("prev") == rh for _, rt in retracts)
            # also treat task-level retract with same task and prev == claim hash as retract for latest result
            if not retracted and retracts:
                retracted = any(rt.get("prev") == (claims[0].get("prev") if claims else None) for _, rt in retracts)
            verified = bool(vlist and any(v["accepted"] for v in vlist))
            trust_moved = bool(verified and not retracted)
            training_eligible = bool(trust_moved)
            if trust_moved:
                evt = {"kind": "verify", "task": task, "result": rh, "worker": worker, "verifier": assigned,
                       "verify_hash": next(v["verify_hash"] for v in vlist if v["accepted"]), "slot": rc.get("slot")}
                trust_events.append(evt)
                trust["events"].append(evt)
                trust["verifiers"][assigned] = trust["verifiers"].get(assigned, 0) + 1
                if worker:
                    trust["workers"][worker] = trust["workers"].get(worker, 0) + 1
                if rh not in trust["training_results"]:
                    trust["training_results"].append(rh)
            if retracted:
                se = {"kind": "retract_slash", "task": task, "result": rh, "worker": worker,
                      "verifier": assigned, "retract_hashes": [h for h, rt in retracts if rt.get("prev") == rh or True][:3],
                      "slot": rc.get("slot")}
                slash_events.append(se)
                trust["slashes"].append(se)
                trust["events"].append(se)
                # undo trust granted by verify and record slash
                if assigned and trust["verifiers"].get(assigned, 0) > 0:
                    trust["verifiers"][assigned] -= 1
                if worker and trust["workers"].get(worker, 0) > 0:
                    trust["workers"][worker] -= 1
                if rh in trust["training_results"]:
                    trust["training_results"].remove(rh)
            result_details.append({
                "result_hash": rh, "worker": worker, "slot": rc.get("slot"), "score": rc.get("score"),
                "eval_set_hash": rc.get("eval_set_hash") or rc.get("eval_set"),
                "assigned_verifier": assigned, "assignment": assignment,
                "verifies": vlist, "verified_by_assigned_verifier": verified,
                "retracted": bool(retracted), "slashed": bool(retracted),
                "trust_moved": trust_moved, "training_eligible": training_eligible,
            })
        t["assigned_verifier"] = assigned_verifiers[-1] if assigned_verifiers else None
        t["assignment"] = (result_details[-1].get("assignment") if result_details else None)
        t["result_flow"] = result_details
        t["verify_hashes_assigned"] = [v["verify_hash"] for v in accepted_all]
        t["verify_hashes_ignored"] = [v["verify_hash"] for v in ignored_all]
        t["trust_moved"] = any(r.get("trust_moved") for r in result_details)
        t["training_eligible"] = any(r.get("training_eligible") for r in result_details)
        t["retracted"] = any(r.get("retracted") for r in result_details)
        t["slashed"] = any(r.get("slashed") for r in result_details)
        t["trust_events"] = trust_events
        t["slash_events"] = slash_events
        t["flow_policy"] = "claim lease -> result -> f-assigned verifier verify (not worker/owner); only assigned verify moves trust/training; retract slashes"
        independent = [v for v in t["verifiers"] if v not in (t["authors"][:1] if t["authors"] else [])]
        if t["slashed"]:
            t["status"] = "retracted_slashed"
        elif any(r.get("verified_by_assigned_verifier") for r in result_details):
            t["status"] = "verified_unconfirmed"
        elif t["verifies"] > 0 and independent:
            t["status"] = "verify_unassigned_ignored"
        elif t["verifies"] > 0:
            t["status"] = "self_verify_only"
        elif t["results"] > 0:
            t["status"] = "result_submitted"
        elif t["claims"] > 0:
            t["status"] = "claimed"
        t["canonical"] = False
        t["note"] = "API-derived from signed holo/cairn/1 posts only; legacy qwg/cairn/1 proof-of-work path disabled; canonical requires k distinct staked verifiers (not yet configured)"
    # Live nondeterminism fields: verifier score + eval-set hash + tolerance band, f takes median of k distinct verifiers (CN5)
    try:
        cairns = [rec.get("cairn") for rec in ordered if isinstance(rec.get("cairn"), dict)]
        man = hc.manifest_from_cairns(cairns)
        by_task = {}
        for h, r in (man.get("results") or {}).items():
            res_c = next((c for c in cairns if hc.cairn_hash(c) == h), None)
            task_id = (res_c or {}).get("task")
            if task_id:
                by_task.setdefault(task_id, []).append(dict(r, result_hash=h))
        for task_id, t in tasks.items():
            rs = sorted(by_task.get(task_id) or [], key=lambda x: x.get("result_hash") or "")
            t["result_verifications"] = rs
            t["verifier_count"] = max([int(r.get("unique_verifier_count") or 0) for r in rs] or [0])
            t["median_scores"] = [r.get("median_score") for r in rs]
            t["eval_set_hashes"] = sorted({e for r in rs for e in (r.get("eval_set_hashes") or [])})
            t["tolerance_band_max"] = max([float(r.get("tolerance_band_max")) for r in rs if r.get("tolerance_band_max") is not None] or [None]) if any(r.get("tolerance_band_max") is not None for r in rs) else None
            tols = [r.get("tolerance_ok") for r in rs if r.get("tolerance_ok") is not None]
            t["tolerance_ok"] = all(tols) if tols else None
            t["median_score"] = rs[-1].get("median_score") if rs else None
            t["nondeterminism_policy"] = "verifier score + eval_set_hash + tolerance_band; f takes median of k distinct verifiers"
    except Exception as e:
        for t in tasks.values():
            t["nondeterminism_error"] = type(e).__name__ + ": " + str(e)[:120]
    pool = _verifier_pool()
    return {"schema": "holoio/cairn-state/1", "tasks": tasks, "task_count": len(tasks), "post_count": len(ordered),
            "canonical": False, "generated_unix": int(time.time()),
            "nondeterminism_policy": "verifier score + eval_set_hash + tolerance_band; f takes median of k distinct verifiers",
            "policy": _cairn_policy(), "legacy_qwg_pow_path": "disabled", "accepted_schema": "holo/cairn/1",
            "verifier_pool": pool, "trust": trust,
            "flow_policy": "claim lease -> result -> f-assigned verifier verify (not worker/owner); only assigned verify moves trust/training; retract slash"}


def _cairns_anchor(store):
    import hashlib
    hashes = sorted(store.get("posts", {}).keys())
    root = hashlib.sha256((":".join(hashes) + ":qwg/cairn/1").encode()).hexdigest()
    schemas = {}
    for rec in (store.get("posts") or {}).values():
        sc = ((rec.get("cairn") or {}).get("schema")) or "qwg/cairn/1"
        schemas[sc] = schemas.get(sc, 0) + 1
    return {"schema": "holoio/cairn-anchor/1", "posts": len(hashes), "merkle_root": root,
            "schemas": schemas,
            "anchor_window_slots": 150, "note": "submit root in Solana memo for finality", "generated_unix": int(time.time())}


def _cairn_submit(body):
    try:
        from swarm import holo_cairn as hc
    except Exception:
        try:
            sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
            sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent / "swarm"))
            import holo_cairn as hc
        except Exception:
            try:
                sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
                from swarm import holo_cairn as hc
            except Exception as e:
                return 500, {"ok": False, "error": "holo_cairn unavailable: " + str(e)[:120]}
    # SPEC v0.50 §12: holo/cairn/1 signed JSON, no proof-of-work, canonical <=2000 bytes.
    if isinstance(body, dict):
        candidate = body.get("cairn", body.get("post", body))
    else:
        candidate = None
    if isinstance(candidate, dict) and candidate.get("schema") == "holo/cairn/1":
        try:
            if not hc.verify_cairn(candidate):
                raise ValueError("verify_cairn failed (schema/fields/signature/size)")
            cairn = candidate
            ch = hc.cairn_hash(cairn)
            ph = ch
            author = cairn["key"]
            record = {"post": cairn, "cairn": cairn, "post_hash": ph, "cairn_hash": ch,
                      "kind": cairn.get("kind"), "author": author, "task": cairn.get("task"),
                      "slot": cairn.get("slot"), "schema": "holo/cairn/1", "received_unix": int(time.time()),
                      "pow_bits_required": 0}
        except Exception as e:
            return 400, {"ok": False, "error": type(e).__name__ + ": " + str(e)[:200]}
    else:
        return 400, {"ok": False, "error": "legacy qwg/cairn/1 proof-of-work path disabled; submit signed holo/cairn/1 JSON with no proof-of-work", "accepted_schema": "holo/cairn/1", "pow_bits_required": 0}
    store = _cairns_load()
    if ph not in store["posts"]:
        store["posts"][ph] = record
        store["order"].append(ph)
        _cairns_save(store)
    state = _cairn_derive(store)
    task = state["tasks"].get(cairn.get("task"))
    return 200, {"ok": True, "verified": True, "post_hash": ph, "cairn_hash": ch, "kind": cairn.get("kind"),
                 "schema": record["schema"], "pow_bits_required": record["pow_bits_required"],
                 "author": author, "task_state": task, "post_count": len(store["posts"])}



_COMPUTE_DUR = {"hour": 1, "day": 24, "week": 168, "month": 720}
_COMPUTE_DIR = pathlib.Path("/var/lib/holowire")
_COMPUTE_OFFERS_FILE = _COMPUTE_DIR / "compute_offers.json"
_COMPUTE_STATE_FILE = _COMPUTE_DIR / "compute_rediscovery.json"
_COMPUTE_LIVE_FILE = _COMPUTE_DIR / "compute_live_offers.json"
_COMPUTE_BAZAAR_URL = "https://api.cdp.coinbase.com/platform/v2/x402/discovery/resources"
_COMPUTE_SOURCES = ["https://holosol.xyz/.well-known/x402.json", "https://rpc.holosol.xyz/.well-known/x402.json", "https://aichat.fyi/.well-known/x402.json"]
_COMPUTE_CACHE = {
    "lock": None, "ts": 0.0, "snapshot": None, "ticks": 0, "last_ms": 0,
    "bazaar_ts": 0.0, "bazaar_pages_ok": 0, "bazaar_pages_failed": 0, "bazaar_total": 0,
    "bazaar_candidates": [], "live_offers": [], "probe_stats": {},
    "last_bazaar_unix": 0, "last_live_unix": 0,
}

_USDC_ASSETS = {
    "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913", "0x3c499c542cef5e3811e1192ce70d8cc03d5c3359",
    "epjfwdd5aufqssqem2qn1xzybapc8g4weggkzwytdt1v",
}
_GPU_VRAM = {
    "rtx 4090": 24, "rtx 3090": 24, "rtx 5090": 32, "rtx 6000": 48, "l40s": 48,
    "h100": 80, "h200": 141, "a100": 80, "b200": 180, "b300": 288,
}

_BAZAAR_ACTION_PATH = re.compile(r"(/rent\b|/sandbox/|/v1/exec\b|/run-code|/code/run|/execute$|/offers/.+/rent|/jobs/paid|/x402/vps-|/gateway/execute/e2b|/v1/agent/run|/python_debug|/api/tool/e2b/run-code)", re.I)
_BAZAAR_PATH_NOISE = re.compile(r"/(status|terminate|stop|delete|list|cancel|health|info|prices?|price-feed|gpu-price-feed|history|index|spot|term|quotes?)(/|$)", re.I)
_BAZAAR_COMPUTE_TERMS = re.compile(
    r"(gpu\s+job|submit\s+(a\s+)?gpu|gpu\s+class|gpu\s+rental|gpu\s+cloud|\brent\s+(a\s+)?(gpu|compute|server|vps|linux\s+server|sandbox)|sandboxed\s+compute|"
    r"compute\s+lease|lease\s+compute|sandbox|sandboxed|code\s+execution|execute\s+code|run\s+code|run-code|runs?\s+python|run\s+untrusted|"
    r"python\s+workspace|isolated\s+docker|ephemeral\s+(cloudflare\s+)?sandbox|managed\s+python\s+3\.11\s+sandbox|python\s+3\.11\s+sandbox|"
    r"vps|vps\s+over\s+x402|linux\s+server|virtual\s+machine|root\s+access|ubuntu\s+(24\.04\s+)?ssh|ssh\s+server|ssh\s+workspace|e2b|stdout|exitcode|real\s+code|"
    r"\b(h100|h200|a100|b200|b300|l40s|rtx\s?\d{4}|cuda|vram)\b|one\s+interruptible\s+hour|exclusive\s+ubuntu|gpu/compute)", re.I)
_BAZAAR_STRONG = re.compile(
    r"(gpu\s+job|submit\s+(a\s+)?gpu|gpu\s+class|gpu\s+rental|\brent\s+(a\s+)?(gpu|compute|server|vps|linux\s+server|sandbox)|sandboxed\s+compute|"
    r"execute\s+code\s+in\s+any|run\s+untrusted\s+python|isolated\s+docker\s+sandbox|ephemeral\s+(cloudflare\s+)?sandbox|managed\s+python\s+3\.11\s+sandbox|"
    r"isolated\s+offline\s+python|one\s+interruptible\s+hour|exclusive\s+ubuntu\s+ssh|temporary\s+ubuntu\s+24\.04\s+ssh|"
    r"disposable\s+vps|linux\s+server\s+for\s+a\s+month|durable\s+asynchronous\s+gpu|sandboxed\s+python\s+code\s+execution|run\s+python\s+code\s+in\s+a\s+sandbox|"
    r"isolated\s+python|run\s+isolated\s+.*code|code\s+in\s+isolated\s+sandbox|sandbox\s+and\s+returns|real\s+code)", re.I)
_BAZAAR_NOISE = re.compile(
    r"(price\s+index|price\s+comparison|price\s+history|prices?\s+per\s+hour|pricing\s+data|pricing\s+records|pricing\s+change|capacity\s+(stress|board)|"
    r"gpu\s+rental\s+prices|gpu\s+cloud\s+price|gpu\s+prices|compare\s+cloud\s+gpu|oracle|attestation|market\s+snapshot|spot\s+price|arbitrage|"
    r"estimate|calculator|history|sizer|advisor|advice|review|audit|weather|twitter|token\s+(price|safety|risk|verdict)|wallet\s+balance|transaction|"
    r"decode|encode|smart\s+contract|top-up|balance\s+top|web\s+search|web\s+scrape|markdown|screenshot|email|sms|domain|dns|whois|transcrib|"
    r"speech|ocr|embedding|chat\s+completions|geocode|flight|stock|crypto\s+price|random|uuid|time\s+zone|current\s+time|ffmpeg|resize|transcod|"
    r"image|video|audio|music|render\s+cost|energy|solar|battery|power\s+\w*\s*cost|news|polymarket|defillama|yield|contracts?\b|classifier|translate|"
    r"detect|rerank|summarize|security\s+scan|job\s+board|job\s+postings|hiring\s+signals|salary|resume|loan|mortgage|rent\s+(index|cap|increase)|"
    r"network\s+status|uptime|availability\s+signal|price\s+dispersion|index\s+per\s+provider|fixing|term\s+structure|bounty|gas\s+price|math\s+expression|gpu[-_\s]?price[-_\s]?feed|price[-_\s]?feed|compute/(spot|term|history|quotes?|index)|spot\s+price|term\s+structure|spot\s+index|batch\s+rendering\s+cost|inference\s+cost|training\s+cost)", re.I)

def _cq1(qs, key, default=""):
    v = (qs or {}).get(key, default)
    if isinstance(v, (list, tuple)):
        v = v[0] if v else default
    return v

def _cqlist(qs, key):
    v = _cq1(qs, key, "")
    return [x.strip().lower() for x in str(v or "").replace("|", ",").split(",") if x.strip()]

def _cqfloat(qs, key, default=None):
    v = _cq1(qs, key, "")
    if v in ("", None):
        return default
    try:
        return float(v)
    except Exception:
        return default

def _cqbool(qs, key, default=None):
    v = _cq1(qs, key, "")
    if v in ("", None):
        return default
    return str(v).lower() in ("1", "true", "yes", "on")

def _chttp(method, url, body=None, timeout=7.0):
    method = (method or "GET").upper()
    h = {"accept": "application/json", "user-agent": "holowire-registry/compute-live-discovery/1"}
    data = None
    if isinstance(body, (dict, list)):
        data = json.dumps(body).encode()
        h["content-type"] = "application/json"
    elif isinstance(body, str) and body:
        data = body.encode()
        h["content-type"] = "application/json"
    req = urllib.request.Request(url, data=(data if method in ("POST", "PUT", "PATCH") else None), method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in (e.headers or {}).items()}, e.read()
    except Exception as e:
        return 0, {}, str(e).encode()

def _cb64json(s):
    try:
        return json.loads(base64.b64decode(str(s) + "=" * (-len(str(s)) % 4)).decode("utf-8", "replace"))
    except Exception:
        return None

def _cquote_from(status, headers, raw):
    if status != 402:
        return None
    data = None
    for hk in ("payment-required", "x-payment-required", "x402-required"):
        if hk in headers:
            d = _cb64json(headers[hk])
            if isinstance(d, dict) and d.get("accepts"):
                data = d; break
    if data is None and "www-authenticate" in headers:
        mm = re.search(r'requirements="([^"]+)"', headers["www-authenticate"])
        if mm:
            d = _cb64json(mm.group(1))
            if isinstance(d, dict) and d.get("accepts"):
                data = d
    body = None
    try:
        body = json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        pass
    if data is None and isinstance(body, dict) and body.get("accepts"):
        data = body
    if data is None:
        return None
    return {"accepts": data.get("accepts") or [], "resource": data.get("resource") or {}, "extensions": data.get("extensions") or {}, "data": data, "body": body}

def _cprice(accepts):
    cands = []
    for a in accepts or []:
        if not isinstance(a, dict):
            continue
        asset = str(a.get("asset") or "").lower(); extra = a.get("extra") or {}
        is_usdc = asset in _USDC_ASSETS or str(extra.get("symbol", "")).upper() == "USDC" or "usd coin" in str(extra.get("name", "")).lower()
        try:
            amt = int(str(a.get("amount") or "0"))
        except Exception:
            amt = 0
        if amt > 0 and is_usdc:
            cands.append((amt, a))
    if not cands:
        for a in accepts or []:
            if not isinstance(a, dict):
                continue
            try:
                amt = int(str(a.get("amount") or "0"))
            except Exception:
                amt = 0
            if amt > 0:
                cands.append((amt, a))
    if not cands:
        return None, []
    amt, _ = min(cands, key=lambda x: x[0])
    ordered = [x[1] for x in sorted(cands, key=lambda x: x[0])]
    return round(amt / 1_000_000.0, 6), ordered

def _cparse_specs(desc, tags=None, url=""):
    text = (str(desc or "") + " " + " ".join(str(t) for t in (tags or [])) + " " + str(url or "")).lower()
    rng = re.sub(r"(\d+(?:\.\d+)?)\s*–\s*(\d+(?:\.\d+)?)", r"\1", text)
    caps = set()
    if re.search(r"\b(gpu|gpus|h100|h200|a100|b200|b300|l40s|rtx\s?\d{4}|cuda|vram|nvidia)\b", text):
        caps.add("gpu")
    if "sandbox" in text:
        caps.add("sandbox")
    if "container" in text or "docker" in text:
        caps.add("container")
    if any(k in text for k in ("execute code", "run code", "code execution", "executes code", "run untrusted", "run python", "python you send", "run-code", "run code", "isolated offline python", "python code", "execute", "isolated sandbox", "ephemeral")):
        caps.add("code-exec"); caps.add("sandbox")
    if "python" in text:
        caps.add("python")
    if any(k in text for k in ("playwright", "chromium", "headless browser")):
        caps.add("browser")
    if "ssh" in text:
        caps.add("ssh")
    if re.search(r"\b(vps|linux server|virtual machine|vm|ubuntu 24\.04 ssh|ubuntu ssh|disposable vps|dedicated server|ssh workspace)\b", text) or "rent a linux server" in text:
        caps.update(["vm", "vps", "server"])
    if "gpu job" in text or "compute" in text or "gpu class" in text or "rent" in text:
        caps.add("compute")
    if "training" in text:
        caps.add("training")
    if "inference" in text:
        caps.add("inference")
    if "job" in text:
        caps.add("job")
    if not caps:
        caps.add("compute")
    res = {"cpu_cores": None, "ram_gb": None, "vram_gb": 0.0, "gpu": False, "gpu_count": 0, "gpu_model": "none", "storage_gb": None, "region": "global", "runtime": "unknown"}
    mm = re.search(r"(\d+(?:\.\d+)?)\s*(?:x\s*)?v?cpus?\b", rng) or re.search(r"(\d+(?:\.\d+)?)\s*cpu\b", rng)
    if mm:
        res["cpu_cores"] = float(mm.group(1))
    mm = re.search(r"(\d+(?:\.\d+)?)\s*(gib|gb|mib|mb)\s*(?:of\s+)?(?:guest\s+|renter\s+)?(?:ram|memory)", rng) or re.search(r"(?:ram|memory)[^0-9]{0,15}(\d+(?:\.\d+)?)\s*(gib|gb|mib|mb)", rng)
    if mm:
        val = float(mm.group(1)); unit = mm.group(2)
        res["ram_gb"] = round(val / 1024.0, 3) if unit in ("mib", "mb") else val
    mm = re.search(r"(\d+(?:\.\d+)?)\s*(tib|tb|gib|gb)\s*(?:logical\s+|encrypted\s+)?(?:nvme|ssd|disk|workspace|storage)", rng) or re.search(r"(?:disk|storage|nvme|ssd)[^0-9]{0,15}(\d+(?:\.\d+)?)\s*(tib|tb|gib|gb)", rng)
    if mm:
        val = float(mm.group(1)); unit = mm.group(2)
        if unit in ("tib", "tb"):
            val *= 1024.0
        res["storage_gb"] = val
    for model, vram in _GPU_VRAM.items():
        if re.search(r"\b" + re.escape(model) + r"\b", text) or (model.startswith("rtx") and re.search(re.escape(model.replace(" ", "")), text)):
            res["gpu_model"] = model; res["vram_gb"] = float(vram); res["gpu"] = True
            cm = re.search(r"(\d+)\s*x\s*" + re.escape(model).replace(r"\ ", r"\s*"), text)
            res["gpu_count"] = max(1, int(cm.group(1))) if cm else 1
            break
    if not res["gpu"] and "gpu" in caps:
        mm = re.search(r"(\d+)\s*gb\s*(?:vram|gpu)", text) or re.search(r"vram[^0-9]{0,8}(\d+)", text)
        res["gpu"] = True; res["gpu_count"] = 1; res["gpu_model"] = "unspecified-gpu"
        res["vram_gb"] = float(mm.group(1)) if mm else 0.0
    if re.search(r"\b(germany|finland|europe|eu\s+default|hel1|helsinki|frankfurt)\b", text) or " eu " in f" {text} ":
        res["region"] = "eu"
    if "ubuntu 24.04" in text:
        res["runtime"] = "ubuntu-24.04"
    elif "python 3.11" in text:
        res["runtime"] = "python-3.11"
    elif "python 3.12" in text:
        res["runtime"] = "python-3.12"
    elif "playwright" in text or "chromium" in text:
        res["runtime"] = "chromium"
    return sorted(caps), res

_COMPUTE_CATALOGS_DEFAULT = [
    {"id": "cdp_x402_bazaar", "url": "https://api.cdp.coinbase.com/platform/v2/x402/discovery/resources", "limit": 1000},
    {"id": "payai_x402_bazaar", "url": "https://facilitator.payai.network/discovery/resources", "limit": 1000},
    {"id": "dexter_x402_bazaar", "url": "https://facilitator.dexter.cash/discovery/resources", "limit": 1000},
]

def _compute_catalogs():
    env = os.environ.get("HOLOIO_COMPUTE_CATALOGS", "")
    if env:
        try:
            arr = json.loads(env)
            if isinstance(arr, list):
                out = []
                for x in arr:
                    if isinstance(x, dict) and x.get("url"):
                        out.append({"id": str(x.get("id") or _chost(x["url"])), "url": str(x["url"]), "limit": int(x.get("limit") or 1000)})
                if out:
                    return out
        except Exception:
            pass
    return list(_COMPUTE_CATALOGS_DEFAULT)

def _bazaar_scan():
    """Dynamic discovery: scan all configured x402 bazaar/catalog feeds live, keep only actionable compute candidates. No provider names hardcoded."""
    import concurrent.futures as _cf
    all_items = []; catalog_meta = []; seen_urls = set()
    for cat in _compute_catalogs():
        cid = cat["id"]; base = cat["url"]; limit = cat["limit"]
        sep = "&" if "?" in base else "?"
        s0, _h0, r0 = _chttp("GET", f"{base}{sep}limit={limit}&offset=0", None, timeout=12)
        meta = {"id": cid, "url": base, "ok": False, "pages_ok": 0, "pages_failed": 0, "total": 0, "items": 0}
        if s0 != 200:
            meta["error"] = "http_" + str(s0); catalog_meta.append(meta); continue
        try:
            first = json.loads(r0.decode("utf-8", "replace"))
        except Exception:
            meta["error"] = "bad_json"; catalog_meta.append(meta); continue
        its = first.get("items") if isinstance(first, dict) else (first if isinstance(first, list) else [])
        its = its or []
        pag = (first.get("pagination") or {}) if isinstance(first, dict) else {}
        total = int(pag.get("total") or len(its))
        meta["ok"] = True; meta["total"] = total; meta["items"] = len(its); meta["pages_ok"] = 1
        all_items.extend(its)
        offsets = list(range(limit, min(total, 60000), limit))[:80]
        failed = 0
        if offsets:
            def _get(off, base=base, limit=limit, sep=sep):
                s, _h, r = _chttp("GET", f"{base}{sep}limit={limit}&offset={off}", None, timeout=14)
                if s != 200:
                    return off, None
                try:
                    d = json.loads(r.decode("utf-8", "replace"))
                    xs = d.get("items") if isinstance(d, dict) else (d if isinstance(d, list) else [])
                    return off, list(xs or [])
                except Exception:
                    return off, None
            with _cf.ThreadPoolExecutor(max_workers=8) as ex:
                for off, xs in ex.map(_get, offsets):
                    if xs is None:
                        failed += 1
                    else:
                        all_items.extend(xs); meta["items"] += len(xs); meta["pages_ok"] += 1
        meta["pages_failed"] = failed
        catalog_meta.append(meta)
    cands = []
    for it in all_items:
        if not isinstance(it, dict):
            continue
        res = str(it.get("resource") or "")
        desc = str(it.get("description") or "")
        if not res or res in seen_urls:
            continue
        text = res + " " + desc
        if _BAZAAR_NOISE.search(text):
            continue
        try:
            if _BAZAAR_PATH_NOISE.search(urllib.parse.urlparse(res).path):
                continue
        except Exception:
            pass
        if not (_BAZAAR_ACTION_PATH.search(res) or _BAZAAR_STRONG.search(desc)):
            continue
        if not _BAZAAR_COMPUTE_TERMS.search(text):
            continue
        seen_urls.add(res)
        tags = it.get("tags")
        if not tags and isinstance(it.get("metadata"), dict):
            tags = it["metadata"].get("tags")
        cands.append({
            "resource": res, "description": desc[:900], "tags": tags if isinstance(tags, list) else [],
            "extensions": it.get("extensions") or {}, "lastUpdated": it.get("lastUpdated"), "quality": it.get("quality"),
            "method": it.get("method"), "inputSchema": it.get("inputSchema"),
        })
    meta_all = {"catalogs": catalog_meta, "items_scanned": len(all_items), "total_reported": sum(m.get("total", 0) for m in catalog_meta), "pages_ok": sum(m.get("pages_ok", 0) for m in catalog_meta), "pages_failed": sum(m.get("pages_failed", 0) for m in catalog_meta), "candidates": len(cands)}
    return cands, meta_all

def _chost(url):
    try:
        return urllib.parse.urlparse(url).netloc.lower().replace("www.", "")
    except Exception:
        return "unknown"

def _chash(s):
    return hashlib.sha256(str(s).encode()).hexdigest()

def _cext_input(item):
    ext = ((item.get("extensions") or {}).get("bazaar") or {}).get("info") or {}
    if not isinstance(ext, dict):
        return "", None
    inp = ext.get("input") or {}
    if not isinstance(inp, dict):
        return "", None
    return str(inp.get("method") or "").upper(), (inp.get("body") if isinstance(inp.get("body"), dict) else None)

def _cdetect_unit(desc, url, body):
    low = (str(desc or "") + " " + str(url or "")).lower()
    if any(k in low for k in ("per month", "/month", "for a month", "30 or 365 days", "monthly")):
        return "per_month"
    if any(k in low for k in ("per hour", "/hr", "/hour", "hourly", "one hour", "one interruptible hour", "per interval", "hourly rate")):
        return "per_hour"
    if isinstance(body, dict) and any(k in body for k in ("est_seconds", "seconds", "duration_seconds")):
        return "per_hour"
    return "per_call"

def _cprice_for(offer, duration, hours):
    unit = offer.get("pricing_unit") or "per_hour"
    base = offer.get("base_price_usd")
    if unit == "per_call":
        return round(float(base if base is not None else (offer.get("hourly_usd") or 0)), 6)
    if unit == "per_month":
        return round(float(base if base is not None else (offer.get("hourly_usd") or 0) * 720.0), 6)
    return round(float(offer.get("hourly_usd") or 0) * hours, 6)

def _cmake_offer(url, desc, caps, res, unit, price, accepts, method, body, sec_field, basis, now, suffix="", extra=None):
    host = _chost(url)
    caps = sorted(set(str(c).lower() for c in (caps or []) if str(c).strip())) or ["compute"]
    res = dict(res or {})
    res.setdefault("gpu", False); res.setdefault("gpu_count", 0); res.setdefault("gpu_model", "none")
    res.setdefault("vram_gb", 0.0); res.setdefault("cpu_cores", None); res.setdefault("ram_gb", None)
    res.setdefault("storage_gb", None); res.setdefault("region", "global"); res.setdefault("runtime", "unknown")
    res.setdefault("bandwidth_tb", 0.0)
    hourly = price if unit == "per_hour" else (round(float(price) / 720.0, 6) if unit == "per_month" else 0.0)
    o = {
        "id": "x402-" + _chash(url + suffix)[:12], "provider": host, "description": str(desc or "")[:520],
        "pricing_unit": unit, "base_price_usd": round(float(price), 6), "hourly_usd": round(float(hourly), 6),
        "isolated": True, "container": ("container" in caps), "sandbox": ("sandbox" in caps),
        "verified": False, "available": True, "capabilities": caps, "resources": res,
        "supported_durations": (["month"] if unit == "per_month" else ["hour", "day", "week", "month"]),
        "x402_accepts": accepts or [], "endpoint": url, "method": method or "POST",
        "body_template": body, "duration_probe_field": sec_field,
        "price_basis": basis, "live_probe": {"status": 402, "at": int(now), "live_pass": True},
        "source": "x402_bazaar_live", "extra": extra or {},
    }
    return o

def _offer_allowed(o):
    if not isinstance(o, dict):
        return False
    url = str(o.get("endpoint") or "")
    try:
        if _BAZAAR_PATH_NOISE.search(urllib.parse.urlparse(url).path):
            return False
    except Exception:
        pass
    text = (url + " " + str(o.get("description") or "")).lower()
    if re.search(r"(gpu[-_\s]?price[-_\s]?feed|price[-_\s]?feed|compute/(spot|term|history)|spot\s+index|term\s+structure)", text):
        return False
    return True

def _catalog_offers(url, desc, tags, item, rent_accepts, now, data, catalog_url):
    out = []
    ext_method, ext_body = _cext_input(item)
    if isinstance(data, dict) and data.get("url") and (data.get("terms") or data.get("title")):
        # single-offer catalog (e.g. rent market offer dict with url + terms)
        ou = str(data.get("url"))
        terms = data.get("terms") or {}
        accepts = list(rent_accepts or [])
        if ou != url:
            st, hd, raw = _chttp("POST", ou, {"request_id": "11111111-1111-4111-8111-111111111111"}, timeout=5.5)
            q = _cquote_from(st, hd, raw)
            if q: accepts = q.get("accepts") or accepts
            if not accepts and isinstance(data.get("payment"), dict):
                accepts = [data["payment"]]
        if not accepts and isinstance(data.get("payment"), dict):
            accepts = [data["payment"]]
        price, _ = _cprice(accepts)
        if price is None:
            return out
        title = str(data.get("title") or desc or "compute offer")
        caps, res = _cparse_specs(title, [], ou)
        if "workspace" in title.lower() or "python" in title.lower():
            caps = sorted(set(caps + ["sandbox", "compute"]))
            if "python" in title.lower(): caps = sorted(set(caps + ["python", "code-exec"]))
        if isinstance(terms, dict):
            if isinstance(terms.get("vcpu"), (int, float)): res["cpu_cores"] = float(terms["vcpu"])
            if isinstance(terms.get("memory_mib"), (int, float)): res["ram_gb"] = round(float(terms["memory_mib"]) / 1024.0, 3)
            if isinstance(terms.get("workspace_bytes"), (int, float)): res["storage_gb"] = round(float(terms["workspace_bytes"]) / (1024.0 ** 3), 4)
            if isinstance(terms.get("seconds"), (int, float)) and float(terms["seconds"]) == 3600: caps = sorted(set(caps + ["compute"]))
        secs = float(terms.get("seconds") or 3600) if isinstance(terms, dict) else 3600
        unit = "per_hour" if secs >= 1800 or "hour" in title.lower() else "per_call"
        b = {"request_id": "11111111-1111-4111-8111-111111111111"} if ou.endswith("/rent") else (ext_body or {})
        out.append(_cmake_offer(ou, title, caps, res, unit, price, accepts, "POST", b, None, "live_catalog_offer", now, extra={"catalog_url": catalog_url, "terms_summary": {k: terms.get(k) for k in ("seconds", "vcpu", "memory_mib", "capacity_slots") if isinstance(terms, dict) and k in terms}}))
        return out
    offers_list = None
    if isinstance(data, list):
        offers_list = data
    elif isinstance(data, dict) and isinstance(data.get("offers"), list):
        offers_list = data["offers"]
    if not isinstance(offers_list, list):
        return out
    for idx, o in enumerate(offers_list[:24]):
        if not isinstance(o, dict):
            continue
        tick = o.get("tickPrice") if o.get("tickPrice") is not None else o.get("tick_price")
        interval = o.get("intervalSeconds") or o.get("interval_seconds") or 3600
        if tick is None:
            continue
        try:
            hourly = float(tick) / 1_000_000.0 * 3600.0 / float(interval)
        except Exception:
            continue
        if hourly <= 0:
            continue
        imgs = " ".join(str(x) for x in (o.get("images") or []))
        desc_o = (desc + " " + imgs).strip()
        caps, res = _cparse_specs(desc_o, tags, url)
        caps = set(caps + ["sandbox", "compute", "container"])
        if "python" in imgs.lower(): caps.add("python")
        if "fetch" in imgs.lower() or "browser" in imgs.lower(): caps.add("browser")
        if "home" in imgs.lower() or "ssh" in imgs.lower() or "hermes" in imgs.lower(): caps.add("ssh")
        if isinstance(o.get("cpu"), (int, float)): res["cpu_cores"] = float(o["cpu"])
        if isinstance(o.get("memoryMiB"), (int, float)): res["ram_gb"] = round(float(o["memoryMiB"]) / 1024.0, 3)
        if isinstance(o.get("home"), dict) and isinstance(o["home"].get("diskGiB"), (int, float)): res["storage_gb"] = float(o["home"]["diskGiB"])
        body = ext_body or ({"offerId": o.get("offerId")} if o.get("offerId") else {})
        out.append(_cmake_offer(url, desc_o, sorted(caps), res, "per_hour", round(hourly, 6), rent_accepts, "POST", body, None, "live_catalog_tickPrice", now, suffix=":" + str(o.get("offerId") or idx), extra={"offer_id": o.get("offerId"), "catalog_url": catalog_url, "tick_price_micro_usdc": tick, "interval_seconds": interval}))
    return out

def _cprobe_candidate(item, now):
    url = str(item.get("resource") or "")
    desc = str(item.get("description") or "")
    tags = item.get("tags") or []
    ext_method, ext_body = _cext_input(item)
    offers = []
    def probe(method, body, u=url):
        st, hd, raw = _chttp(method, u, (body if method != "GET" else None), timeout=5.5)
        return st, _cquote_from(st, hd, raw), raw
    # 1) GPU class rates listed in description + probe template body with gpu_class
    rates = re.findall(r"([A-Za-z0-9][A-Za-z0-9 \-]{1,24}?)\s+\$([0-9.]+)\s*/\s*hr", desc, re.I)
    if rates and isinstance(ext_body, dict) and "gpu_class" in ext_body:
        for name, rate in rates[:8]:
            slug = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
            b = copy.deepcopy(ext_body); b["gpu_class"] = slug
            sec_field = None
            for f in ("est_seconds", "seconds", "duration_seconds"):
                if f in b:
                    try: b[f] = 3600
                    except Exception: pass
                    sec_field = f; break
            st, q, raw = probe(ext_method or "POST", b)
            price, accepts = _cprice((q or {}).get("accepts") or [])
            if price is None:
                continue
            caps, res = _cparse_specs(desc + " " + name, tags, url)
            c2, r2 = _cparse_specs(name)
            if r2.get("gpu"):
                res.update({"gpu": True, "gpu_model": r2["gpu_model"], "vram_gb": r2["vram_gb"], "gpu_count": 1})
            else:
                for model, vram in _GPU_VRAM.items():
                    if model in name.lower() or model.replace(" ", "") in name.lower().replace(" ", ""):
                        res.update({"gpu": True, "gpu_model": model, "vram_gb": float(vram), "gpu_count": 1}); break
            offers.append(_cmake_offer(url, desc + " [" + name + "]", caps, res, "per_hour", price, accepts, ext_method or "POST", b, sec_field, "live_probe_gpu_class_rate", now, suffix=":" + slug, extra={"gpu_class": slug, "description_hourly_usd": float(rate)}))
        return offers
    # 2) generic probe attempts
    attempts = []
    if isinstance(ext_body, dict):
        b = copy.deepcopy(ext_body)
        for f in ("est_seconds", "seconds", "duration_seconds"):
            if f in b:
                try: b[f] = 3600
                except Exception: pass
                break
        attempts.append((ext_method or "POST", b))
    attempts += [("GET", None), ("POST", {})]
    quote = None; used_method = None; used_body = None; seen_a = set()
    for m, b in attempts:
        key = (m, json.dumps(b, sort_keys=True) if isinstance(b, (dict, list)) else str(b))
        if key in seen_a: continue
        seen_a.add(key)
        st, q, raw = probe(m, b)
        if q:
            quote = q; used_method = m; used_body = b; break
    # 3) catalog discovery for rent endpoints
    catalog_offers = []
    pu = urllib.parse.urlparse(url)
    if "/rent" in pu.path.lower():
        cu = f"{pu.scheme}://{pu.netloc}/v1/offers"
        st2, hd2, raw2 = _chttp("GET", cu, None, timeout=5.5)
        if st2 == 200:
            try:
                cd = json.loads(raw2.decode("utf-8", "replace"))
                catalog_offers = _catalog_offers(url, desc, tags, item, (quote or {}).get("accepts") or [], now, cd, cu)
            except Exception:
                catalog_offers = []
    if catalog_offers:
        offers.extend(catalog_offers)
    # 4) generic single offer from live 402 quote (skip if catalog already produced offer for exact endpoint)
    have_exact = any(str(o.get("endpoint")) == url for o in catalog_offers)
    if quote and used_method and not have_exact:
        price, accepts = _cprice(quote.get("accepts") or [])
        if price is not None:
            unit = _cdetect_unit(desc, url, used_body)
            caps, res = _cparse_specs(desc, tags, url)
            sec_field = None
            if isinstance(used_body, dict):
                for f in ("est_seconds", "seconds", "duration_seconds"):
                    if f in used_body: sec_field = f; break
                if sec_field and used_body.get(sec_field) == 3600: unit = "per_hour"
            offers.append(_cmake_offer(url, desc, caps, res, unit, price, accepts, used_method, used_body, sec_field, "live_probe_" + unit, now))
    uniq = {}
    for o in offers:
        if o and _offer_allowed(o): uniq[o["id"]] = o
    return list(uniq.values())

def _compute_sources_check():
    discovered = []; checked = []
    for u in _COMPUTE_SOURCES:
        ok = False; n = 0; hints = []
        try:
            j = fetch(u, timeout=2.2)
            if isinstance(j, dict):
                ok = True
                for r in (j.get("resources") or []):
                    if isinstance(r, str):
                        n += 1
                        if any(k in r.lower() for k in ("compute", "gpu", "container", "sandbox", "cairn")):
                            hints.append(r); discovered.append({"source": u, "resource": r})
        except Exception:
            pass
        checked.append({"url": u, "ok": ok, "resources": n, "compute_hints": hints[:8]})
    return checked, discovered[:30]

def _clive_refresh():
    import concurrent.futures as _cf
    t0 = time.time()
    now_f = time.time()
    bazaar_interval = max(60, int(os.environ.get("HOLOIO_COMPUTE_BAZAAR_S", "300") or "300"))
    need_bazaar = (not _COMPUTE_CACHE["bazaar_candidates"]) or (now_f - float(_COMPUTE_CACHE["bazaar_ts"] or 0) >= bazaar_interval)
    bazaar_meta = _COMPUTE_CACHE.get("bazaar_meta") or {"catalogs": [], "items_scanned": 0, "total_reported": 0, "pages_ok": 0, "pages_failed": 0, "candidates": 0}
    if need_bazaar:
        try:
            cands, meta = _bazaar_scan()
        except Exception as e:
            cands, meta = [], {"catalogs": [], "pages_ok": 0, "pages_failed": 1, "total_reported": 0, "error": type(e).__name__ + ":" + str(e)[:120]}
        if cands:
            _COMPUTE_CACHE["bazaar_candidates"] = cands[:120]
            _COMPUTE_CACHE["bazaar_ts"] = now_f
            _COMPUTE_CACHE["bazaar_meta"] = meta
            _COMPUTE_CACHE["last_bazaar_unix"] = int(now_f)
            bazaar_meta = meta
        elif _COMPUTE_CACHE.get("bazaar_candidates"):
            bazaar_meta = dict(meta or {}); bazaar_meta["stale_candidates_used"] = len(_COMPUTE_CACHE["bazaar_candidates"])
        else:
            bazaar_meta = meta
    checked, hints = _compute_sources_check()
    cands = list(_COMPUTE_CACHE.get("bazaar_candidates") or [])
    live_offers = []; stats = {"candidates": len(cands), "live_pass": 0, "failed": 0, "offers": 0, "errors": []}
    if cands:
        def _work(it):
            try:
                return it.get("resource"), _cprobe_candidate(it, now_f)
            except Exception as e:
                return it.get("resource"), []
        with _cf.ThreadPoolExecutor(max_workers=10) as ex:
            for res_url, offs in ex.map(_work, cands):
                if offs:
                    stats["live_pass"] += 1
                    live_offers.extend(offs)
                else:
                    stats["failed"] += 1
    # dedupe live offers; newest live probe wins
    uniq = {}
    for o in live_offers:
        if _offer_allowed(o): uniq[o["id"]] = o
    live_offers = list(uniq.values())
    stats["offers"] = len(live_offers)
    # dynamic removal: offers absent from this live pass are gone (no static carryover)
    _COMPUTE_CACHE["live_offers"] = live_offers
    _COMPUTE_CACHE["probe_stats"] = stats
    _COMPUTE_CACHE["last_live_unix"] = int(time.time())
    _COMPUTE_CACHE["ticks"] = int(_COMPUTE_CACHE.get("ticks", 0)) + 1
    _COMPUTE_CACHE["last_ms"] = int((time.time() - t0) * 1000)
    _COMPUTE_CACHE["ts"] = time.time()
    snapshot = {
        "checked": checked, "discovered": hints + [{"source": "x402_catalogs", "resource": "scanned:" + str(bazaar_meta.get("items_scanned", bazaar_meta.get("total_reported", 0))), "candidates": len(cands), "catalogs": bazaar_meta.get("catalogs", [])}],
        "offers": live_offers, "now": int(time.time()), "bazaar": bazaar_meta, "probe_stats": stats, "warming": False,
    }
    _COMPUTE_CACHE["snapshot"] = snapshot
    try:
        _COMPUTE_DIR.mkdir(parents=True, exist_ok=True)
        state = {
            "schema": "holoio/compute-rediscovery/2", "ticks": _COMPUTE_CACHE["ticks"],
            "last_discovery_unix": _COMPUTE_CACHE["last_live_unix"], "last_discovery_ms": _COMPUTE_CACHE["last_ms"],
            "bazaar": bazaar_meta, "sources_checked": checked, "probe_stats": stats,
            "live_offer_count": len(live_offers), "bazaar_candidate_count": len(cands),
            "offers_summary": [{k: o.get(k) for k in ("id", "provider", "pricing_unit", "base_price_usd", "hourly_usd", "capabilities", "resources", "endpoint", "supported_durations")} for o in live_offers],
            "policy": "no hardcoded providers: offers added only when live probe returns 402 x402 quote or live catalog+quote; offers removed on failed live probe",
        }
        _COMPUTE_STATE_FILE.write_text(json.dumps(state))
        _COMPUTE_LIVE_FILE.write_text(json.dumps({"updated_unix": int(time.time()), "probe_stats": stats, "offers": live_offers}))
    except Exception:
        pass
    return snapshot

def _compute_rediscover(force=False):
    import threading as _th
    if _COMPUTE_CACHE["lock"] is None:
        _COMPUTE_CACHE["lock"] = _th.Lock()
    if force:
        with _COMPUTE_CACHE["lock"]:
            if _COMPUTE_CACHE.get("refreshing"):
                snap = _COMPUTE_CACHE.get("snapshot")
                if snap is not None:
                    return snap
            _COMPUTE_CACHE["refreshing"] = True
        try:
            return _clive_refresh()
        finally:
            _COMPUTE_CACHE["refreshing"] = False
    with _COMPUTE_CACHE["lock"]:
        snap = _COMPUTE_CACHE.get("snapshot")
        if snap is not None and not _COMPUTE_CACHE.get("bazaar_due_force"):
            return snap
    # cold start: serve an immediate warming snapshot (native offer still works) instead of blocking on network I/O
    return {"checked": [], "discovered": [], "offers": [], "now": int(time.time()), "bazaar": _COMPUTE_CACHE.get("bazaar_meta") or {"catalogs": [], "items_scanned": 0, "total_reported": 0, "pages_ok": 0, "pages_failed": 0, "candidates": 0}, "probe_stats": _COMPUTE_CACHE.get("probe_stats") or {}, "warming": _COMPUTE_CACHE.get("snapshot") is None}

def _compute_rediscovery_loop():
    interval = max(5, int(os.environ.get("HOLOIO_COMPUTE_REDISCOVERY_S", "30") or "30"))
    while True:
        try:
            _compute_rediscover(force=True)
        except Exception:
            pass
        time.sleep(interval)

def _compute_norm_offer(raw):
    if not isinstance(raw, dict):
        return None
    caps = raw.get("capabilities")
    if isinstance(caps, str):
        caps = [x.strip().lower() for x in caps.replace("|", ",").split(",") if x.strip()]
    caps = [str(x).lower() for x in (caps or []) if str(x).strip()]
    for key in ("capability", "kind", "type"):
        if raw.get(key):
            caps.extend([str(x).strip().lower() for x in str(raw.get(key)).replace("|", ",").split(",") if str(x).strip()])
    res = dict(raw.get("resources") or {}) if isinstance(raw.get("resources"), dict) else {}
    def num(v):
        try: return float(v)
        except Exception: return 0.0
    gpu_count = int(num(res.get("gpu_count", 0)))
    gpu_model = str(res.get("gpu_model") or "").strip()
    if gpu_model and gpu_model.lower() not in ("none", "0", "false", "cpu") and gpu_count <= 0:
        gpu_count = 1
    res["gpu_count"] = gpu_count
    res["gpu_model"] = gpu_model or ("none" if gpu_count <= 0 else "unspecified-gpu")
    res["cpu_cores"] = num(res.get("cpu_cores", raw.get("cpu_cores", 0))) or 0
    res["ram_gb"] = num(res.get("ram_gb", 0))
    res["vram_gb"] = num(res.get("vram_gb", 0))
    res["storage_gb"] = num(res.get("storage_gb", 0))
    res["region"] = str(res.get("region") or raw.get("region") or "global").lower()
    res["gpu"] = bool(gpu_count > 0)
    res.setdefault("runtime", "unspecified")
    res.setdefault("bandwidth_tb", 0.0)
    iso = bool(raw.get("isolated", True)); cont = bool(raw.get("container", False)); sand = bool(raw.get("sandbox", raw.get("sandboxed", iso)))
    if iso and "isolated" not in caps: caps.append("isolated")
    if cont and "container" not in caps: caps.append("container")
    if sand and "sandbox" not in caps: caps.append("sandbox")
    if gpu_count > 0 and "gpu" not in caps: caps.append("gpu")
    if "cpu" not in caps: caps.append("cpu")
    caps = sorted(set(caps))
    hu = num(raw.get("hourly_usd"))
    durs = raw.get("durations") if isinstance(raw.get("durations"), dict) else {}
    if hu <= 0:
        hu = num((durs.get("hour") or {}).get("price_usd")) or 0.05
    out = {
        "id": str(raw.get("id") or "provider-offer")[:80], "provider": str(raw.get("provider") or "x402-provider")[:80],
        "description": str(raw.get("description") or "compute offer")[:520], "hourly_usd": round(hu, 6),
        "isolated": iso, "container": cont, "sandbox": sand, "verified": bool(raw.get("verified", False)),
        "available": bool(raw.get("available", True)), "capabilities": caps, "resources": res,
        "pricing_unit": raw.get("pricing_unit") or "per_hour",
        "base_price_usd": raw.get("base_price_usd"), "supported_durations": raw.get("supported_durations") or ["hour", "day", "week", "month"],
        "x402_accepts": raw.get("x402_accepts") or [], "endpoint": raw.get("endpoint"), "method": raw.get("method"),
        "body_template": raw.get("body_template"), "duration_probe_field": raw.get("duration_probe_field"),
        "price_basis": raw.get("price_basis"), "live_probe": raw.get("live_probe"), "source": raw.get("source") or "operator_offer",
        "catalog_url": raw.get("catalog_url"), "raw_offer": raw,
    }
    return out

def _compute_catalog(snapshot):
    native = {
        "id": "holoio-build-isolate", "provider": "holoio-local",
        "description": "Per-build isolated Worker isolate + sandboxed iframe preview, optional Cairn provenance, charge via live bonding-curve credits; Cairn passthrough optional",
        "hourly_usd": float(os.environ.get("HOLOIO_BUILD_HOURLY_USD", "0.05")), "isolated": True, "container": False, "sandbox": True,
        "verified": False, "available": True, "capabilities": ["build", "deploy", "html", "preview", "sandbox", "web"],
        "resources": {"cpu_cores": 1, "ram_gb": 1, "vram_gb": 0, "gpu_count": 0, "gpu_model": "none", "storage_gb": 1, "region": "global", "runtime": "worker-v8"},
        "pricing_unit": "per_hour", "price_basis": "native bonding-curve credits x duration multiplier",
        "extra": {"isolation": "per-build Worker isolate + sandboxed iframe", "billing": "aichat /api/build/run prepaid credits from live curve x duration multiplier", "cairn_passthrough": "optional"},
    }
    raws = [native]
    try:
        if _COMPUTE_OFFERS_FILE.exists():
            data = json.loads(_COMPUTE_OFFERS_FILE.read_text())
            if isinstance(data, dict): data = data.get("offers") or []
            if isinstance(data, list): raws.extend(data)
    except Exception:
        pass
    try:
        env_offers = json.loads(os.environ.get("HOLOIO_COMPUTE_OFFERS_JSON", "") or "[]")
        if isinstance(env_offers, list): raws.extend(env_offers)
    except Exception:
        pass
    raws.extend(snapshot.get("offers") or [])
    out = []; seen = set()
    for raw in raws:
        o = _compute_norm_offer(raw)
        if not o or o["id"] in seen: continue
        seen.add(o["id"]); out.append(o)
    return out

def _compute_requirements(qs):
    caps = _cqlist(qs, "capability") + _cqlist(qs, "capabilities") + _cqlist(qs, "resource") + _cqlist(qs, "resources")
    return {
        "capabilities": sorted(set(caps)), "gpu": _cqbool(qs, "gpu", None),
        "gpu_count": _cqfloat(qs, "gpu_count", None), "gpu_model": str(_cq1(qs, "gpu_model", "") or "").lower() or None,
        "min_vram_gb": _cqfloat(qs, "min_vram_gb", _cqfloat(qs, "vram_gb", None)),
        "min_ram_gb": _cqfloat(qs, "min_ram_gb", _cqfloat(qs, "ram_gb", None)),
        "min_cpu_cores": _cqfloat(qs, "min_cpu_cores", _cqfloat(qs, "min_cpu", _cqfloat(qs, "cpu_cores", _cqfloat(qs, "cpu", None)))),
        "min_storage_gb": _cqfloat(qs, "min_storage_gb", _cqfloat(qs, "storage_gb", _cqfloat(qs, "disk_gb", None))),
        "container": _cqbool(qs, "container", None), "isolated": _cqbool(qs, "isolated", None),
        "sandbox": _cqbool(qs, "sandbox", None), "verified": _cqbool(qs, "verified", None),
        "region": str(_cq1(qs, "region", "") or "").lower() or None, "provider": str(_cq1(qs, "provider", "") or "").lower() or None,
        "max_usd": _cqfloat(qs, "max_usd", _cqfloat(qs, "max_price_usd", _cqfloat(qs, "budget_usd", None))),
        "runtime": str(_cq1(qs, "runtime", "") or "").lower() or None,
    }

def _compute_match(offer, req, hours, duration="hour"):
    res = offer["resources"]; caps = set(offer["capabilities"]); miss = []; matched = []
    sup = offer.get("supported_durations")
    if sup and duration not in sup:
        miss.append("duration:" + duration + " not supported (supported=" + ",".join(sup) + ")")
    for c in req["capabilities"]:
        if c == "gpu": ok = res["gpu"] or "gpu" in caps
        elif c in ("vram", "vram_gb"): ok = res["vram_gb"] > 0
        elif c in ("ram", "memory", "ram_gb"): ok = res["ram_gb"] > 0
        elif c in ("cpu", "cores", "cpu_cores"): ok = res["cpu_cores"] > 0
        elif c in ("disk", "storage", "storage_gb", "ssd", "nvme"): ok = res["storage_gb"] > 0
        elif c in ("container", "docker", "oci"): ok = offer["container"] or "container" in caps
        elif c in ("sandbox", "sandboxed"): ok = offer["sandbox"] or "sandbox" in caps
        elif c in ("isolated", "isolation"): ok = offer["isolated"]
        elif c in ("code-exec", "exec", "execute"): ok = "code-exec" in caps or "exec" in caps or offer["sandbox"]
        else: ok = c in caps
        if ok: matched.append(c)
        else: miss.append("capability:" + c)
    if req["gpu"] is True and not res["gpu"]: miss.append("gpu=true")
    if req["gpu"] is False and res["gpu"]: miss.append("gpu=false")
    if req["gpu_count"] is not None and res["gpu_count"] < req["gpu_count"]: miss.append("gpu_count>=" + str(req["gpu_count"]))
    if req["gpu_model"] and req["gpu_model"] not in str(res["gpu_model"]).lower(): miss.append("gpu_model~" + req["gpu_model"])
    if req["min_vram_gb"] is not None and res["vram_gb"] < req["min_vram_gb"]: miss.append("vram_gb>=" + str(req["min_vram_gb"]))
    if req["min_ram_gb"] is not None and res["ram_gb"] < req["min_ram_gb"]: miss.append("ram_gb>=" + str(req["min_ram_gb"]))
    if req["min_cpu_cores"] is not None and res["cpu_cores"] < req["min_cpu_cores"]: miss.append("cpu_cores>=" + str(req["min_cpu_cores"]))
    if req["min_storage_gb"] is not None and res["storage_gb"] < req["min_storage_gb"]: miss.append("storage_gb>=" + str(req["min_storage_gb"]))
    if req["container"] is True and not (offer["container"] or "container" in caps): miss.append("container=true")
    if req["isolated"] is True and not offer["isolated"]: miss.append("isolated=true")
    if req["sandbox"] is True and not (offer["sandbox"] or "sandbox" in caps): miss.append("sandbox=true")
    if req["verified"] is True and not offer["verified"]: miss.append("verified=true")
    if req["region"] and req["region"] != "any" and res["region"] != req["region"] and res["region"] != "global": miss.append("region=" + req["region"])
    if req["provider"] and req["provider"] not in offer["provider"].lower(): miss.append("provider~" + req["provider"])
    if req["runtime"] and req["runtime"] not in str(res["runtime"]).lower(): miss.append("runtime~" + req["runtime"])
    price = _cprice_for(offer, duration, hours)
    if req["max_usd"] is not None and price > req["max_usd"]: miss.append("price_usd<=" + str(req["max_usd"]))
    return (len(miss) == 0), miss, matched

def _compute_rank(offer, req, hours, now, duration):
    caps = set(offer["capabilities"]); res = offer["resources"]
    price = _cprice_for(offer, duration, hours); micro = max(1, int(round(price * 1_000_000)))
    credits = max(1, int(round(price * 20000)))
    accepts = list(offer.get("x402_accepts") or [])
    unit = offer.get("pricing_unit") or "per_hour"
    accept_note = ""
    if unit == "per_hour" and duration != "hour" and not offer.get("duration_probe_field"):
        accept_note = "accepts are the live observed provider quote; quote.price_usd is hourly_usd x duration; provider may bill per interval/hour, extend via provider API"
    elif unit == "per_call":
        accept_note = "live per-call x402 quote; price is per call, not hourly rental"
    elif unit == "per_month":
        accept_note = "live monthly x402 quote"
    cap_bonus = 1.25 * sum(1 for c in req["capabilities"] if c in caps or (c == "gpu" and res["gpu"]) or (c == "container" and offer["container"]) or (c == "sandbox" and offer["sandbox"]) or (c == "isolated" and offer["isolated"]))
    res_bonus = (0.25 if res["cpu_cores"] > 0 else 0) + (0.25 if res["ram_gb"] > 0 else 0) + (0.5 if res["gpu"] else 0) + (0.15 if res["storage_gb"] > 0 else 0)
    score = (3.0 if offer["verified"] else 1.0) + (0.75 if offer.get("source") == "x402_bazaar_live" else 0.0) + (2.5 if offer["isolated"] else 0.0) + (2.0 if offer["container"] else 0.0) + (1.0 if offer["sandbox"] else 0.0) + (1.5 if offer["available"] else 0.0) + max(0.0, 1.0 - float(offer["hourly_usd"] or price or 0)) + cap_bonus + res_bonus
    if unit == "per_call" and duration in ("week", "month"):
        score -= 3.0
    elif unit == "per_call" and duration == "day":
        score -= 1.0
    o = {
        "id": offer["id"], "provider": offer["provider"], "description": offer["description"],
        "duration": duration, "hours": hours, "pricing_unit": unit, "price_basis": offer.get("price_basis"),
        "hourly_usd": offer.get("hourly_usd"), "price_usd": price, "price_micro_usdc": micro, "credits_equiv": credits,
        "isolated": offer["isolated"], "container": offer["container"], "sandbox": offer["sandbox"],
        "verified": offer["verified"], "available": offer["available"], "capabilities": offer["capabilities"], "resources": res,
        "score": round(score, 3), "x402": {"version": 2, "price_usd": price, "accepts": accepts, "quote_note": accept_note} if accepts else None,
        "endpoint": offer.get("endpoint"), "method": offer.get("method"), "source": offer.get("source"),
        "live_probe": offer.get("live_probe"), "supported_durations": offer.get("supported_durations"),
        "quote_expires_unix": now + 60,
    }
    if offer.get("body_template") is not None:
        o["body_template"] = offer.get("body_template")
    if offer.get("duration_probe_field"):
        o["duration_probe_field"] = offer.get("duration_probe_field")
    if offer.get("catalog_url"):
        o["catalog_url"] = offer.get("catalog_url")
    return o

def _cprobe_duration(offer, duration, hours):
    """Re-probe a metered external provider live for exact requested duration; returns updated (price, accepts, basis) or None."""
    field = offer.get("duration_probe_field")
    body = offer.get("body_template")
    url = offer.get("endpoint")
    if not field or not isinstance(body, dict) or not url:
        return None
    b = copy.deepcopy(body); b[field] = int(hours * 3600)
    st, hd, raw = _chttp(offer.get("method") or "POST", url, b, timeout=7.0)
    q = _cquote_from(st, hd, raw)
    if not q:
        return None
    price, accepts = _cprice(q.get("accepts") or [])
    if price is None:
        return None
    return {"price_usd": price, "accepts": accepts, "body_template": b, "duration_field": field, "duration_s": int(hours * 3600)}

_VRAM_TIERS = [8, 16, 24, 48, 80, 141, 180, 288]
_RAM_TIERS = [1, 2, 4, 8, 16, 32, 64, 128, 256]
_CPU_TIERS = [1, 2, 4, 8, 16, 32, 64]
_STORAGE_TIERS = [10, 25, 50, 100, 250, 500, 1000, 2000]

def _tier_up(v, tiers):
    try:
        v = float(v)
    except Exception:
        return float(tiers[0])
    for t in tiers:
        if t >= v:
            return float(t)
    return float(tiers[-1])

def _compute_classify(qs, explicit_req):
    """Overguess classifier: infer required capabilities/resources from free text (task/prompt/model/workload).
    Invariant: inferred requirements are always >= guessed need (rounded UP to tiers) and are UNIONED with explicit filters;
    inferred requirements are exposed so callers can see why offers were filtered. Never weakens explicit filters."""
    qs = qs or {}
    parts = []
    for k in ("task", "prompt", "query", "need", "text", "workload", "model", "job", "description", "goal", "use", "work"):
        v = _cq1(qs, k, "")
        if v not in ("", None):
            parts.append(str(v))
    text = " ".join(parts).strip()
    low = text.lower()
    inf_caps = set(); inf_res = {}; rules = []; inferred_pref = {}
    # GPU / model-size inference (overguess VRAM)
    gpu_terms = bool(re.search(r"\b(gpu|gpus|cuda|nvidia|vram|h100|h200|a100|b200|l40s|rtx\s?\d{4}|train|training|fine-?tune|lora|pretrain|inference|vllm|llm|diffusion|render|model)\b", low)) or (bool(explicit_req.get("capabilities")) and "gpu" in explicit_req.get("capabilities", [])) or explicit_req.get("gpu") is True or (explicit_req.get("min_vram_gb") or 0) > 0
    if gpu_terms:
        inf_caps.add("gpu")
        vram = 24.0
        pm = re.search(r"\b(\d+(?:\.\d+)?)\s*b\b", low)
        if pm:
            params = float(pm.group(1))
            vram = max(24.0, params * 2.5)  # overguess weights + KV + overhead
            rules.append("model_" + str(params) + "B_vram_overguess_" + str(round(vram, 1)) + "GB")
        preferred = {}
        if any(k in low for k in ("train", "training", "fine-tune", "finetune", "lora", "pretrain", "pre-train", "rlhf", "distill")):
            vram = max(vram, 80.0); preferred = {"ram_gb": 32.0, "cpu_cores": 4.0, "storage_gb": 100.0}
            rules.append("training_overguess_vram80_pref_ram32_cpu4_storage100")
        elif any(k in low for k in ("inference", "serve", "serving", "vllm", "llm", "chat", "benchmark", "quant", "gguf", "embedding")):
            vram = max(vram, 24.0); preferred = {"ram_gb": 16.0}
            rules.append("inference_overguess_vram24_pref_ram16")
        if preferred:
            # hard inferred requirements stay capability + gpu/vram; ram/cpu/storage are preferred guidance so providers that do not declare them are not hidden
            inferred_pref = preferred
        inf_res["gpu"] = True
        inf_res["gpu_count"] = max(1.0, explicit_req.get("gpu_count") or 0.0)
        if re.search(r"\b(8x|4x|2x|multi-?gpu|multi-?node)\b", low):
            inf_res["gpu_count"] = max(inf_res["gpu_count"], 2.0); rules.append("multi_gpu_overguess_count2")
        # if explicit min_vram is larger, preserve (handled in merge max); tier up inferred
        inf_res["min_vram_gb"] = _tier_up(vram, _VRAM_TIERS)
        if "min_vram_gb" not in inf_res: rules.append("gpu_vram_overguess_" + str(int(inf_res["min_vram_gb"])) + "GB")
    # Build/canvas task inference
    if re.search(r"\b(build|canvas|html|web\s?app|webapp|preview|share|deploy|frontend|front-end|site|landing\s+page)\b", low):
        inf_caps.update(["build", "sandbox", "preview"]); rules.append("build_canvas_overguess_build_sandbox_preview")
    # Code execution / sandbox inference
    if re.search(r"\b(sandbox|run\s+code|run-code|run\s+python|runs?\s+python|execute|exec|code\s+execution|python\s+script|script|container|docker|kubernetes|k8s|function)\b", low):
        inf_caps.update(["sandbox", "code-exec"]); rules.append("code_exec_overguess_sandbox_code_exec")
        if re.search(r"\b(container|docker|kubernetes|k8s|oci)\b", low):
            inf_caps.add("container"); rules.append("container_overguess")
        if "python" in low:
            inf_caps.add("python")
    if re.search(r"\b(playwright|browser|scrape|crawl|chromium|headless)\b", low):
        inf_caps.update(["browser", "sandbox"]); rules.append("browser_overguess")
    if re.search(r"\b(vps|linux\s+server|virtual\s+machine|ubuntu\s+(24\.04\s+)?ssh|ssh\s+server|ssh\s+workspace|dedicated\s+server)\b", low) or ("ssh" in low and "server" in low):
        inf_caps.update(["vm", "vps", "server"]); rules.append("vps_overguess_vm_vps_server")
        if "ssh" in low: inf_caps.add("ssh")
    inferred = {"capabilities": sorted(inf_caps)}
    for k in ("gpu", "gpu_count", "min_vram_gb", "min_ram_gb", "min_cpu_cores", "min_storage_gb"):
        if k in inf_res:
            inferred[k] = inf_res[k]
    if inferred_pref:
        inferred["preferred_resources"] = inferred_pref
    return {
        "version": "holoio/compute-classifier/1", "input_text": text[:500], "overguess": True,
        "policy": "best-guess with deliberate overguess: inferred resources rounded UP to tiers; inferred capabilities/resources unioned with explicit filters; explicit filters never weakened; inferred requirements reported separately",
        "inferred": inferred, "rules_fired": rules,
    }

def _apply_classifier(explicit_req, cls):
    req = dict(explicit_req)
    inf = (cls or {}).get("inferred") or {}
    caps = set(req.get("capabilities") or []) | set(inf.get("capabilities") or [])
    req["capabilities"] = sorted(caps)
    for k in ("gpu_count", "min_vram_gb", "min_ram_gb", "min_cpu_cores", "min_storage_gb"):
        v = inf.get(k)
        if v is None:
            continue
        cur = req.get(k)
        req[k] = float(max(float(cur), float(v))) if cur is not None else float(v)
    if inf.get("gpu") is True and req.get("gpu") is not True:
        req["gpu"] = True
    return req

def _compute_good_payload(qs=None):
    qs = qs or {}
    duration = str(_cq1(qs, "duration", "hour") or "hour").lower()
    if duration not in _COMPUTE_DUR: duration = "hour"
    task = str(_cq1(qs, "task", "build") or "build").lower()
    hours = _COMPUTE_DUR[duration]
    explicit_req = _compute_requirements(qs)
    cls = _compute_classify(qs, explicit_req)
    req = _apply_classifier(explicit_req, cls)
    snap = _compute_rediscover(force=False)
    now = int(time.time()); now_f = time.time()
    rubric = [
        "capability fit: requested capability/resources are matched against declared offer capabilities/resources, not guessed",
        "live pass only: external offers are added only when their endpoint answers live with an x402 402 quote or live catalog+quote; failed live probes remove them",
        "isolated compute: per-build/per-tenant sandbox or container, never shared chat state",
        "receipts and provenance: signed receipts/cairns where available, no fake verification",
        "x402 rails: USDC accepts on Solana/Base/X Layer, exact or upto, clear payTo/asset/amount",
        "transparent duration price: hour/day/week/month quotes with expiry and rediscovery",
        "24/7 availability and rediscovery: background loop re-checks Bazaar sources and re-probes offers continuously",
    ]
    all_offers = _compute_catalog(snap)
    eligible = []; rejected = []
    for offer in all_offers:
        if not offer.get("available"):
            rejected.append({"id": offer["id"], "provider": offer["provider"], "reasons": ["unavailable"]}); continue
        ok, miss, matched = _compute_match(offer, req, hours, duration)
        if ok:
            q = _compute_rank(offer, req, hours, now, duration); q["matched_capabilities"] = matched; eligible.append(q)
        else:
            rejected.append({"id": offer["id"], "provider": offer["provider"], "capabilities": offer.get("capabilities"), "reasons": miss})
    eligible.sort(key=lambda o: (-float(o.get("score", 0)), float(o.get("price_usd", 1e9)), str(o.get("id"))))
    caps_known = sorted({c for o in all_offers for c in o.get("capabilities", [])})
    res_known = {
        "gpu_models": sorted({str(o["resources"].get("gpu_model")) for o in all_offers}),
        "max_cpu_cores": max([o["resources"].get("cpu_cores", 0) or 0 for o in all_offers] or [0]),
        "max_ram_gb": max([o["resources"].get("ram_gb", 0) or 0 for o in all_offers] or [0]),
        "max_vram_gb": max([o["resources"].get("vram_gb", 0) or 0 for o in all_offers] or [0]),
        "max_storage_gb": max([o["resources"].get("storage_gb", 0) or 0 for o in all_offers] or [0]),
        "regions": sorted({str(o["resources"].get("region")) for o in all_offers}),
    }
    interval_s = max(5, int(os.environ.get("HOLOIO_COMPUTE_REDISCOVERY_S", "30") or "30"))
    bazaar_s = max(60, int(os.environ.get("HOLOIO_COMPUTE_BAZAAR_S", "300") or "300"))
    last_unix = int(_COMPUTE_CACHE["ts"] or now)
    bazaar = snap.get("bazaar") or {}
    pstats = snap.get("probe_stats") or {}
    external_count = len([o for o in all_offers if o.get("source") == "x402_bazaar_live"])
    return {
        "schema": "holoio/compute-good/4", "question": "what is good compute?", "task": task, "duration": duration,
        "durations_supported": list(_COMPUTE_DUR.keys()), "duration_hours": dict(_COMPUTE_DUR),
        "requirements": req, "requirements_explicit": explicit_req, "classifier": cls, "rubric": rubric, "sources_checked": snap.get("checked") or [],
        "discovered_resources": (snap.get("discovered") or [])[:40],
        "capabilities_known": caps_known, "resources_known": res_known,
        "offers": eligible[:50], "rejected_offers": rejected[:40], "selected": eligible[0] if eligible else None,
        "offer_count": len(eligible), "catalog_offer_count": len(all_offers), "live_external_offer_count": external_count,
        "checked_unix": last_unix, "valid_until_unix": now + 60, "cache_age_ms": int((now_f - float(_COMPUTE_CACHE["ts"] or now_f)) * 1000),
        "warming": bool(snap.get("warming")),
        "rediscovery": {
            "mode": "24/7", "warming": bool(snap.get("warming")), "interval_s": interval_s, "bazaar_interval_s": bazaar_s,
            "policy": "dynamic live-pass discovery: scan x402 Bazaar, live-probe compute endpoints, add only live 402/catalog passes, remove failed probes; no hardcoded provider registry",
            "background_ticks": int(_COMPUTE_CACHE["ticks"]), "last_discovery_unix": int(_COMPUTE_CACHE.get("last_live_unix") or last_unix),
            "last_discovery_ms": int(_COMPUTE_CACHE["last_ms"]), "next_rediscovery_unix": last_unix + interval_s,
            "bazaar": bazaar, "bazaar_last_scan_unix": int(_COMPUTE_CACHE.get("last_bazaar_unix") or 0),
            "probe_stats": pstats, "state_file": str(_COMPUTE_STATE_FILE), "offers_file": str(_COMPUTE_OFFERS_FILE),
            "live_offers_file": str(_COMPUTE_LIVE_FILE),
        },
        "canonical": False, "self_run": True,
    }

def _compute_rent_out(body):
    body = body or {}
    duration = str(body.get("duration") or "hour").lower()
    if duration not in _COMPUTE_DUR: duration = "hour"
    task = str(body.get("task") or "build").lower()
    qs = {"duration": [duration], "task": [task]}
    for k in ("capability", "capabilities", "resource", "resources", "gpu", "gpu_count", "gpu_model", "min_vram_gb", "vram_gb", "min_ram_gb", "ram_gb", "min_cpu_cores", "min_cpu", "cpu_cores", "cpu", "min_storage_gb", "storage_gb", "disk_gb", "container", "isolated", "sandbox", "verified", "region", "provider", "max_usd", "max_price_usd", "budget_usd", "runtime", "task", "prompt", "query", "need", "text", "workload", "model", "job", "description", "goal", "use", "work"):
        if k in body and body[k] is not None:
            v = body[k]
            if isinstance(v, list): v = ",".join(str(x) for x in v)
            qs[k] = [str(v)]
    good = _compute_good_payload(qs)
    sel = good.get("selected")
    if not sel:
        return 503, {"ok": False, "error": "no_compute_offer_matches_capability_resources", "requirements": good.get("requirements"), "capabilities_known": good.get("capabilities_known"), "resources_known": good.get("resources_known"), "rejected_offers": good.get("rejected_offers"), "requirements_explicit": good.get("requirements_explicit"), "classifier": good.get("classifier"), "what_is_good_compute": good.get("rubric"), "rediscovery": good.get("rediscovery"), "note": "Only live-passing offers are listed; discovered providers come from live x402 Bazaar scan + endpoint probes, no hardcoded registry."}
    # exact duration re-probe for metered external offers
    sel = dict(sel)
    fresh = None
    if sel.get("source") == "x402_bazaar_live" and sel.get("duration_probe_field") and _COMPUTE_DUR[duration] > 1:
        try:
            fresh = _cprobe_duration({"endpoint": sel.get("endpoint"), "method": sel.get("method"), "body_template": sel.get("body_template"), "duration_probe_field": sel.get("duration_probe_field")}, duration, _COMPUTE_DUR[duration])
        except Exception:
            fresh = None
        if fresh:
            sel["price_usd"] = fresh["price_usd"]; sel["price_micro_usdc"] = max(1, int(round(fresh["price_usd"] * 1_000_000)))
            sel["credits_equiv"] = max(1, int(round(fresh["price_usd"] * 20000)))
            if sel.get("x402"):
                sel["x402"] = dict(sel["x402"]); sel["x402"]["accepts"] = fresh["accepts"]; sel["x402"]["price_usd"] = fresh["price_usd"]; sel["x402"]["quote_note"] = "live duration probe " + str(fresh["duration_s"]) + "s"
            sel["body_template"] = fresh["body_template"]
            sel["duration_probe_refreshed"] = True
    accepts = ((sel.get("x402") or {}).get("accepts")) or []
    quote_for_resp = {k: sel.get(k) for k in ("id", "provider", "description", "duration", "hours", "pricing_unit", "price_basis", "hourly_usd", "price_usd", "price_micro_usdc", "credits_equiv", "isolated", "container", "sandbox", "verified", "capabilities", "resources", "endpoint", "method", "source", "live_probe", "supported_durations", "body_template", "duration_probe_field", "duration_probe_refreshed", "score", "matched_capabilities", "quote_expires_unix") if sel.get(k) is not None}
    is_external = sel.get("source") == "x402_bazaar_live"
    passthru = None
    if is_external:
        passthru = {
            "endpoint": sel.get("endpoint"), "method": sel.get("method") or "POST", "body_template": sel.get("body_template"),
            "payment_header": "PAYMENT-SIGNATURE or X-PAYMENT (x402 v2) with the provider accepts below",
            "note": "Call provider endpoint directly with x402 payment to consume externally; OR use prepaid HoloIO credits via aichat /api/build/run for native isolated build compute.",
        }
    return 402, {
        "x402Version": 2,
        "error": "Payment Required: x402 compute rent " + duration + " (" + str(sel.get("price_usd")) + " USD, USDC on Solana/Base/X Layer) or prepaid HoloIO credits via aichat /api/build/run",
        "resource": {"url": "https://rpc.holosol.xyz/holoio/v1/compute/rent", "serviceName": "HoloIO x402 compute broker (dynamic live discovery)", "description": "Rent or consume x402 compute for hour/day/week/month matched by capability+resources; offers are live-probed, never hardcoded; Cairn passthrough optional", "mimeType": "application/json"},
        "accepts": accepts, "quote": quote_for_resp, "passthru": passthru,
        "requirements": good.get("requirements"), "requirements_explicit": good.get("requirements_explicit"), "classifier": good.get("classifier"), "capabilities_known": good.get("capabilities_known"), "resources_known": good.get("resources_known"),
        "what_is_good_compute": good.get("rubric"), "rediscovery": good.get("rediscovery"),
        "prepaid_alternative": {"endpoint": "https://aichat.fyi/api/build/run", "header": "X-Holosol-Session", "rule": "live bonding-curve credits x duration multiplier", "durations": ["hour", "day", "week", "month"]},
        "cairn_passthrough": {"endpoint": "https://rpc.holosol.xyz/cairn/runs", "optional": True},
        "note": "Dynamic live-pass x402 compute quote; provider-specific passthru included when selected offer is external.",
    }

def _openapi_payload():
    """OpenAPI 3.1 description of the public HoloIO/Cairn gateway routes."""
    json_body = {"application/json": {"schema": {"type": "object"}}}
    ok_json = {"200": {"description": "OK", "content": json_body}}
    def op(summary, method="get", body=False, params=None):
        o = {"summary": summary, "responses": dict(ok_json)}
        if body:
            o["requestBody"] = {"required": True, "content": json_body}
        if params:
            o["parameters"] = params
        return {method: o}
    paths = {
        "/holoio/v1/run": op("Run HoloIO-1 exact codec and return signed hr1 receipt", "post", True),
        "/holoio/v1/pubkey": op("Pinned HoloIO-1 Ed25519 receipt signing public key"),
        "/holoio/v1/bench": op("Live bench cycle rows, counts, runners and per-row numbers"),
        "/holoio/v1/pricing": op("Deterministic scoped bonding-curve realtime pricing quotes"),
        "/holoio/v1/compute/good": op("What is good compute? dynamic live-pass x402 compute discovery across bazaars + capability/resources + overguess classifier, 24/7 rediscovery"),
        "/holoio/v1/compute/rent": op("x402 compute rent quote/challenge/passthru by capability+resources for hour/day/week/month with live provider passthru (cairn optional)", "post", True),
        "/v1/models": op("Dynamic graph-discovered model registry (slot-pinned hash list)"),
        "/holoio/v1/cairns": op("List protocol cairns", "get", params=[{"name": "task", "in": "query", "schema": {"type": "string"}}]),
        "/holoio/v1/cairns/policy": op("Signed cairn transport policy (holo/cairn/1 only, no PoW, HOLOIO stake tier interface)"),
        "/holoio/v1/cairns/verifiers": op("Configured verifier pool and deterministic f-assignment rule"),
        "/holoio/v1/cairns/state": op("API-derived protocol cairn task state"),
        "/holoio/v1/cairns/anchor": op("Protocol store merkle root for Solana memo anchoring"),
        "/cairn/openapi.json": op("Cairn fact-graph engine OpenAPI schema"),
        "/cairn/projects": op("List Cairn projects"),
        "/cairn/runs": op("Create persistent recursive Cairn run (X-Holosol-Session required)", "post", True),
        "/cairn/runs/stats": op("Cairn run status counts, active runs, spend"),
        "/cairn/runs/{run_id}": op("Run state, workers, spend, steps, next_calls", params=[{"name": "run_id", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/cairn/runs/{run_id}/progress": op("Caller progress peek: board, workers, spend, recent steps", params=[{"name": "run_id", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/cairn/runs/{run_id}/board": op("Run project facts/intents/hints board", params=[{"name": "run_id", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/cairn/runs/{run_id}/workers": op("Run worker agent roster", params=[{"name": "run_id", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/cairn/runs/{run_id}/charges": op("Run billing ledger with receipts and raw responses", params=[{"name": "run_id", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/cairn/runs/{run_id}/sources": op("Live research sources fetched by run tools with sha256", params=[{"name": "run_id", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/cairn/runs/{run_id}/citations": op("Citations linking live sources to run facts", params=[{"name": "run_id", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/cairn/runs/{run_id}/plan": op("Run plan steps and status", params=[{"name": "run_id", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/cairn/runs/{run_id}/events": op("Ordered run steps", params=[{"name": "run_id", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/cairn/runs/{run_id}/stream": op("SSE progress stream", params=[{"name": "run_id", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/cairn/runs/{run_id}/step": op("Execute one run step", "post", True, params=[{"name": "run_id", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/cairn/runs/{run_id}/resume": op("Resume a blocked run or replace session/budget", "post", True, params=[{"name": "run_id", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/cairn/runs/{run_id}/cancel": op("Cancel an active run", "post", False, params=[{"name": "run_id", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/cairn/runs/{run_id}/hints": op("Inject a hint into a run", "post", True, params=[{"name": "run_id", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/cairn/settings": op("Cairn engine timeout settings"),
        "/cairn/projects/{project_id}": op("Get or delete a Cairn project", params=[{"name": "project_id", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/cairn/projects/{project_id}/hints": op("Add hint to Cairn project", "post", True, params=[{"name": "project_id", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/cairn/projects/{project_id}/intents": op("Create Cairn intent", "post", True, params=[{"name": "project_id", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/cairn/projects/{project_id}/complete": op("Complete Cairn project toward goal", "post", True, params=[{"name": "project_id", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/cairn/projects/{project_id}/reopen": op("Reopen completed Cairn project", "post", True, params=[{"name": "project_id", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/cairn/projects/{project_id}/export": op("Export Cairn project YAML/timeline", params=[{"name": "project_id", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/cairn/projects/{project_id}/status": op("Update Cairn project status", "put", True, params=[{"name": "project_id", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/cairn/projects/{project_id}/title": op("Update Cairn project title", "put", True, params=[{"name": "project_id", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/llms.txt": op("Discovery llms.txt"),
        "/.well-known/x402.json": op("Discovery x402 resource catalog"),
        "/.well-known/mcp.json": op("Discovery MCP server card"),
        "/.well-known/agent-card.json": op("Discovery A2A agent card"),
        "/health": op("Registry health"),
        "/v1/chat/completions": op("OpenAI-compatible routed chat completions (JSON + SSE; tools/tool_calls; response_format)", "post", True),
        "/v1/completions": op("Legacy OpenAI completions (JSON + SSE)", "post", True),
        "/v1/messages": op("Anthropic Messages (JSON + full SSE event set; tools/tool_use/tool_result)", "post", True),
        "/v1/messages/count_tokens": op("Anthropic count_tokens", "post", True),
        "/v1/messages/batches": op("Anthropic message batches create/list", "post", True),
        "/v1/messages/batches/{batch_id}": op("Anthropic batch retrieve", params=[{"name": "batch_id", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/v1/messages/batches/{batch_id}/results": op("Anthropic batch results NDJSON", params=[{"name": "batch_id", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/v1/responses": op("OpenAI Responses / Open Responses (JSON + typed SSE events)", "post", True),
        "/v1/responses/{response_id}": op("Retrieve stored Responses object", params=[{"name": "response_id", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/v1beta/models/{model}:generateContent": op("Gemini generateContent", "post", True, params=[{"name": "model", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/v1beta/models/{model}:streamGenerateContent": op("Gemini streamGenerateContent SSE", "post", True, params=[{"name": "model", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/v1beta/models/{model}:countTokens": op("Gemini countTokens", "post", True, params=[{"name": "model", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/v1beta/models/{model}:embedContent": op("Gemini embedContent", "post", True, params=[{"name": "model", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/v1beta/models/{model}:batchEmbedContents": op("Gemini batchEmbedContents", "post", True, params=[{"name": "model", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/api/chat": op("Ollama chat (JSON + NDJSON stream)", "post", True),
        "/api/generate": op("Ollama generate (JSON + NDJSON stream)", "post", True),
        "/api/tags": op("Ollama tags list"),
        "/api/embed": op("Ollama embed", "post", True),
        "/api/embeddings": op("Ollama legacy embeddings", "post", True),
        "/completion": op("llama.cpp native completion (JSON + SSE)", "post", True),
        "/v1/embeddings": op("OpenAI embeddings", "post", True),
        "/v1/rerank": op("Jina-style rerank", "post", True),
        "/v2/embed": op("Cohere v2 embed", "post", True),
        "/v2/rerank": op("Cohere v2 rerank", "post", True),
        "/v2/chat": op("Cohere v2 chat (JSON + SSE)", "post", True),
        "/v1/files": op("OpenAI files upload/list", "post", True),
        "/v1/files/{file_id}": op("OpenAI file metadata or delete", params=[{"name": "file_id", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/v1/files/{file_id}/content": op("OpenAI file content", params=[{"name": "file_id", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/v1/batches": op("OpenAI batches create/list", "post", True),
        "/v1/batches/{batch_id}": op("OpenAI batch retrieve", params=[{"name": "batch_id", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/v1/batches/{batch_id}/cancel": op("OpenAI batch cancel", "post", False, params=[{"name": "batch_id", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/upload/v1beta/files": op("Gemini files upload (multipart)", "post", True),
        "/v1beta/files": op("Gemini files list/json upload", "post", True),
        "/v1beta/files/{file_id}": op("Gemini file metadata or delete", params=[{"name": "file_id", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/model/{modelId}/converse": op("AWS Bedrock Converse", "post", True, params=[{"name": "modelId", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/model/{modelId}/converse-stream": op("AWS Bedrock ConverseStream AWS eventstream", "post", True, params=[{"name": "modelId", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/v1/projects/{project}/locations/{location}/publishers/google/models/{model}:predict": op("Vertex predict", "post", True, params=[{"name": "project", "in": "path", "required": True, "schema": {"type": "string"}}, {"name": "location", "in": "path", "required": True, "schema": {"type": "string"}}, {"name": "model", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/v1/projects/{project}/locations/{location}/publishers/google/models/{model}:generateContent": op("Vertex generateContent", "post", True, params=[{"name": "project", "in": "path", "required": True, "schema": {"type": "string"}}, {"name": "location", "in": "path", "required": True, "schema": {"type": "string"}}, {"name": "model", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/openai/deployments/{deployment}/chat/completions": op("Azure OpenAI deployments chat", "post", True, params=[{"name": "deployment", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/mistral/v1/chat/completions": op("Mistral native path alias", "post", True),
        "/groq/openai/v1/chat/completions": op("Groq native path alias", "post", True),
        "/together/v1/chat/completions": op("Together native path alias", "post", True),
        "/deepseek/chat/completions": op("DeepSeek native path alias", "post", True),
        "/xai/v1/chat/completions": op("xAI native path alias", "post", True),
        "/openrouter/api/v1/chat/completions": op("OpenRouter native path alias", "post", True),
        "/v1/moderations": op("OpenAI moderation (lexical baseline)", "post", True),
        "/holoio/v1/input": op("Generic input encodings (JSON, multipart, base64/data URL, remote URL, raw bytes) with hr1 receipt", "post", True),
        "/holoio/v1/stream": op("Vercel AI SDK data stream (UI Message Stream v1 + legacy)", "post", True),
        "/holoio/ws": op("WebSocket transport (RFC6455 upgrade)", "get"),
        "/holoio/mcp": op("MCP 2026-07-28 stateless Streamable HTTP endpoint", "post", True),
        "/holoio/mcp/server-card.json": op("MCP 2026-07-28 server card"),
        "/holoio/mcp/spans": op("OpenTelemetry GenAI spans recorded by the MCP server"),
        "/holoio/a2a": op("A2A JSON-RPC endpoint (message/send, message/stream, tasks/get, tasks/cancel)", "post", True),
        "/holoio/.well-known/agent-card.json": op("HoloIO A2A agent card"),
        "/holoio/ag-ui": op("AG-UI event stream (SSE)", "post", True),
        "/holoio/rtc/offer": op("WebRTC SDP offer/answer signaling for the HoloIO data-channel transport (ICE UDP 20000-20099)", "post", True),
        "/holoio/rtc/health": op("WebRTC transport health and active peers"),
        "/holoio/v1/onnx/health": op("ONNX serving health (HoloIO-1 opset 18 onnxruntime)"),
        "/holoio/v1/onnx/manifest": op("ONNX export manifest: sha256, shapes, parity, runtime"),
        "/holoio/v1/onnx/run": op("ONNX forward run: ids int64[1..128] -> logits summary and last logits with hr1 receipt", "post", True),
        "/holoio/v1/onnx/constrained": op("Grammar-constrained greedy byte decode over HoloIO-1 ONNX with GBNF grammar and hr1 receipt", "post", True),
        "/holoio/v1/onnx/json_schema": op("JSON Schema 2020-12 constrained greedy decode over HoloIO-1 ONNX with hr1 receipt", "post", True),
        "/holoio/v1/onnx/challenge": op("Slot-hash-derived weight challenge over HoloIO-1 challenge ONNX (top-k logits at fixed layers 2/4/6, temp 0, hr1 receipt)", "post", True),
        "/holoio/v1/onnx/challenge/verify": op("Reference-node verification of a submitted weight-challenge response", "post", True),
        "/holoio/v1/mime/health": op("MIME pipeline health and pinned processor versions"),
        "/holoio/v1/mime/processors": op("MIME pipeline capabilities and replay policy"),
        "/holoio/v1/mime/process": op("Any-MIME-in/any-MIME-out deterministic pipeline with per-stage hashes inside hr1 receipt", "post", True),
        "/v1/audio/transcriptions": op("OpenAI-compatible speech to text (faster-whisper tiny.en greedy, hr1 receipt)", "post", True),
        "/v1/audio/translations": op("OpenAI-compatible speech translation to English (faster-whisper tiny.en, hr1 receipt)", "post", True),
        "/v1/audio/speech": op("OpenAI-compatible text to speech (espeak-ng wav/mp3, hr1 receipt)", "post", True),
        "/v1/listen": op("Deepgram-style WebSocket live speech-to-text (faster-whisper tiny.en greedy, hr1 receipt)", "get"),
        "/v1/text-to-speech/{voice_id}": op("ElevenLabs-style TTS audio with hr1 receipt", "post", True, params=[{"name": "voice_id", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/v1/text-to-speech/{voice_id}/stream": op("ElevenLabs-style chunked streaming TTS audio with hr1 receipt", "post", True, params=[{"name": "voice_id", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/v1/voices": op("ElevenLabs-style voice list with hr1 receipt"),
        "/holoio/v1/audio-ws/health": op("Streaming audio service health"),
        "/models/{model}": op("Hugging Face Inference task endpoint text-generation (JSON + SSE token stream)", "post", True, params=[{"name": "model", "in": "path", "required": True, "schema": {"type": "string"}}]),
        "/holoio/acp": op("Agent Client Protocol over HTTP NDJSON", "post", True),
    }
    paths["/holoio/v1/cairns"]["post"] = {"summary": "Submit signed holo/cairn/1 cairn only (no proof-of-work; legacy qwg path disabled)", "requestBody": {"required": True, "content": json_body}, "responses": dict(ok_json)}
    import re as _re
    for _p, _v in paths.items():
        for _m, _o in _v.items():
            if isinstance(_o, dict) and "summary" in _o:
                _o.setdefault("operationId", _m + "_" + _re.sub(r"[^A-Za-z0-9]+", "_", _p).strip("_"))
    return {
        "openapi": "3.1.0",
        "info": {"title": "HoloIO Gateway + Cairn Run API", "version": "0.50.0", "description": "OpenAPI 3.1 description of the live HoloIO public routes."},
        "servers": [{"url": "https://rpc.holosol.xyz"}],
        "paths": paths,
        "components": {"schemas": {}},
    }



_BUILD_CACHE = {"ts": 0.0, "obj": None}
_BUILD_LOCK = __import__("threading").Lock()


def build_cached(ttl: float = 5.0):
    now = time.time()
    with _BUILD_LOCK:
        if _BUILD_CACHE["obj"] is not None and now - _BUILD_CACHE["ts"] < ttl:
            return _BUILD_CACHE["obj"]
        obj = build()
        _BUILD_CACHE.update({"ts": time.time(), "obj": obj})
        return obj

_REG_SIGN = {"key": None, "slot": 0, "slot_ts": 0.0, "key_ts": 0.0}
_REG_RPC = ["https://api.mainnet-beta.solana.com", "https://solana-rpc.publicnode.com", "https://solana.drpc.org"]
def _reg_key():
    now = time.time()
    kp = pathlib.Path("/etc/holoio/keys/holoio1_ed25519.json")
    if _REG_SIGN["key"] is not None and now - _REG_SIGN["key_ts"] < 30 and kp.exists():
        return _REG_SIGN["key"]
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    d = json.loads(kp.read_text())
    key = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(d["seed_hex"]))
    _REG_SIGN["key"] = (key, str(d.get("key_id") or "holo-gw"))
    _REG_SIGN["key_ts"] = now
    return _REG_SIGN["key"]
def _reg_slot():
    now = time.time()
    if _REG_SIGN["slot"] > 0 and now - _REG_SIGN["slot_ts"] < 4.0:
        return _REG_SIGN["slot"]
    for url in _REG_RPC:
        try:
            req = urllib.request.Request(url, data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "getSlot", "params": [{"commitment": "finalized"}]}).encode(), headers={"Content-Type": "application/json", "User-Agent": "holowire-registry/0.50"})
            with urllib.request.urlopen(req, timeout=3) as r:
                slot = int(json.loads(r.read())["result"])
                if slot > 0:
                    _REG_SIGN["slot"] = slot; _REG_SIGN["slot_ts"] = now
                    return slot
        except Exception:
            continue
    return SLOT
def reg_receipt_header(body: bytes) -> str:
    key, kid = _reg_key()
    slot = _reg_slot()
    def canon(o): return json.dumps(o, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    def b64u(raw): return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")
    rc = {"body": hashlib.sha256(body).hexdigest(), "f": "holo-f/1", "id": hashlib.sha256(os.urandom(32)).hexdigest(),
          "input_sha": hashlib.sha256(b"holowire-registry").hexdigest(), "kind": "registry", "model_sha": hashlib.sha256(b"holowire-registry/0.50").hexdigest(),
          "output_sha": hashlib.sha256(body).hexdigest(), "payment": None, "sig_alg": "ed25519", "slot": int(slot), "ts": int(time.time() * 1000),
          "v": "holo/receipt/1", "verification": {"ref": None, "status": "unverified"}}
    pb64 = b64u(canon(rc))
    sig = key.sign(f"hr1.{kid}.{pb64}".encode("ascii"))
    return f"hr1.{kid}.{pb64}.{b64u(sig)}"


_DIV_CACHE = {"ts": 0.0, "obj": None}

def _diversity_payload():
    """Live per-pool semantic diversity monitor against held-out external public docs (AC2)."""
    now = time.time()
    if _DIV_CACHE["obj"] is not None and now - _DIV_CACHE["ts"] < 30.0:
        return _DIV_CACHE["obj"]
    root = pathlib.Path("/opt/holoio-bench")
    for pth in (str(root), str(root / "scripts")):
        if pth not in sys.path:
            sys.path.insert(0, pth)
    import random
    import train_hfindex_specialists as T
    from swarm import diversity as D
    ext_path = root / "diversity_external.json"
    ext_data = json.loads(ext_path.read_text())
    external = []
    sets = {}
    for name, rec in (ext_data.get("sets") or {}).items():
        txts = [str(t) for t in (rec.get("texts") or [])]
        sets[name] = {"task": rec.get("task"), "n": len(txts)}
        external.extend(txts)
    if not external:
        raise RuntimeError("no held-out external texts configured")
    ext_stats = D.measure_pool(external, external)
    pools = []
    def build_pool(pool_id, base_model, seeds, per_seed_cat):
        texts = []
        cats = list(T.CATEGORIES)
        for seed in seeds:
            for cat in cats:
                rng = random.Random(seed + (sum(map(ord, cat)) * 1009))
                for _ in range(per_seed_cat):
                    pr, an = T.gen_example(rng, cat)
                    texts.append(str(pr) + " " + str(an))
        metrics = D.measure_pool(texts, external)
        ok, reason = D.should_train(metrics, ext_stats, D.DEFAULT_THRESHOLDS)
        return {
            "pool": pool_id, "base_model": base_model, "seeds": seeds, "categories": len(cats),
            "samples_per_category_per_seed": per_seed_cat, "n": len(texts),
            "metrics": metrics, "should_train": bool(ok), "should_train_reason": reason,
            "thresholds": dict(D.DEFAULT_THRESHOLDS),
        }
    pools.append(build_pool("qwen3.5-0.8b-specialists", "Qwen/Qwen3.5-0.8B", [8401, 8402, 8403], 4))
    pools.append(build_pool("qwen4-35b-a3b-specialists", "Qwen/Qwen4-35B-A3B", [8401], 6))
    obj = {
        "schema": "holoio/diversity-monitor/1", "generated_unix": int(now),
        "source": "deterministic hfindex category generators for registered specialist base pools; external held-out set = lm-evaluation-harness public docs snapshot on node",
        "train_policy": "deterministic outside generator only; market traffic not used and not assumed to fix collapse",
        "market_traffic_assumed": False, "live_monitoring": True, "cache_ttl_s": 30, "canonical": False,
        "external": {"path": str(ext_path), "sha256": ext_data.get("sha256"), "n": len(external), "sets": sets, "source": ext_data.get("source")},
        "external_stats": ext_stats, "pools": pools,
        "all_pools_diverse": all(p["should_train"] for p in pools),
        "blocked_pools": [p["pool"] for p in pools if not p["should_train"]],
    }
    _DIV_CACHE.update({"ts": now, "obj": obj})
    return obj


def _lanes_status_payload():
    """M22 lanes monitor readout; continuous samples written by holoio-lanes-monitor.timer."""
    now = int(time.time())
    path = pathlib.Path(os.environ.get("LANES_MONITOR_FILE", "/mnt/holosol/lanes_monitor.json"))
    out = {"schema": "holoio/lanes-status/1", "generated_unix": int(now), "monitor_file": str(path)}
    try:
        m = json.loads(path.read_text())
    except Exception as e:
        out.update({"available": False, "error": type(e).__name__ + ": " + str(e)[:160], "never_parked": False})
        return out
    updated = int(m.get("updated_unix") or 0)
    stale = max(0, now - updated)
    lanes = m.get("lanes") or {}
    inactive = sorted([k for k, v in lanes.items() if not (isinstance(v, dict) and v.get("active"))])
    out.update({
        "available": True, "host": m.get("host"), "monitor_updated_unix": updated, "stale_seconds": stale,
        "monitor_fresh": stale <= 120, "monitor_timer_active": bool(m.get("monitor_timer_active")),
        "samples_total": int(m.get("samples_total") or 0), "paused_samples_total": int(m.get("paused_samples_total") or 0),
        "consecutive_active": int(m.get("consecutive_active") or 0),
        "first_sample_unix": m.get("first_sample_unix"), "last_sample_unix": m.get("last_sample_unix"),
        "all_lanes_active": bool(m.get("all_lanes_active")), "inactive_lanes": inactive,
        "lanes": {k: (v.get("active") if isinstance(v, dict) else False) for k, v in lanes.items()},
        "bench": m.get("bench"),
        "never_parked": bool(m.get("all_lanes_active") and int(m.get("paused_samples_total") or 0) == 0 and stale <= 120),
        "note": "Continuous monitor checks every HoloIO systemd lane, local HTTP health, and both bench runner heartbeats; paused_samples_total must stay 0.",
    })
    return out


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/health":
            return self._send(200, {"ok": True, "service": "holowire-registry/2", "dynamic": True})
        if path == "/holoio/v1/pricing":
            return self._send(200, _pricing_payload())
        if path == "/holoio/v1/compute/good":
            from urllib.parse import parse_qs, urlparse
            return self._send(200, _compute_good_payload(parse_qs(urlparse(self.path).query)))
        if path == "/holoio/v1/diversity":
            try:
                return self._send(200, _diversity_payload())
            except Exception as e:
                return self._send(500, {"error": "diversity monitor failed: " + type(e).__name__ + ": " + str(e)[:200]})
        if path == "/holoio/v1/lanes/status":
            return self._send(200, _lanes_status_payload())
        if path in ("/holoio/openapi.json", "/holoio/v1/openapi.json", "/openapi.json"):
            return self._send(200, _openapi_payload())
        if path == "/holoio/v1/cairns":
            from urllib.parse import parse_qs, urlparse
            qs = parse_qs(urlparse(self.path).query)
            store = _cairns_load()
            if qs.get("state"):
                return self._send(200, _cairn_derive(store))
            items = [store["posts"][h] for h in store["order"] if h in store["posts"]]
            task = (qs.get("task") or [None])[0]; kind = (qs.get("kind") or [None])[0]
            if task: items = [x for x in items if x.get("task") == task or x.get("cairn", {}).get("task") == task]
            if kind: items = [x for x in items if x.get("kind") == kind]
            return self._send(200, {"schema": "holoio/cairn-store/1", "posts": items[-200:], "count": len(items), "state": _cairn_derive(store)})
        if path == "/holoio/v1/cairns/policy":
            return self._send(200, _cairn_policy())
        if path == "/holoio/v1/cairns/verifiers":
            return self._send(200, {"schema": "holoio/cairn-verifiers/1", "verifier_pool": _verifier_pool(),
                                    "assignment_rule": "f_assign=sha256('holoio/f-assign/1|slot|task|result_hash') mod len(eligible_pool)",
                                    "stake_tier": _cairn_policy().get("stake_tier"), "canonical": False})
        if path == "/holoio/v1/cairns/state":
            return self._send(200, _cairn_derive(_cairns_load()))
        if path == "/holoio/v1/cairns/anchor":
            return self._send(200, _cairns_anchor(_cairns_load()))
        if path not in ("/v1/models", "/holoio/v1/manifest", "/holoio/manifest", "/manifest"):
            return self._send(404, {"error": "not found"})
        return self._send(200, build_cached())
    def do_POST(self):
        path = self.path.split("?", 1)[0]
        try:
            n = int(self.headers.get("content-length", "0"))
            body = json.loads(self.rfile.read(n)) if 0 < n <= 262144 else {}
        except Exception as e:
            return self._send(400, {"ok": False, "error": "bad json: " + str(e)})
        if path == "/holoio/v1/compute/rent":
            code, out = _compute_rent_out(body)
            return self._send(code, out)
        if path != "/holoio/v1/cairns":
            return self._send(404, {"error": "not found"})
        code, out = _cairn_submit(body)
        return self._send(code, out)

    def _send(self, code, obj):
        raw = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()
        hdr = None
        if code == 200:
            try:
                hdr = reg_receipt_header(raw)
            except Exception:
                hdr = None
        self.send_response(code)
        self.send_header("content-type", "application/json; charset=utf-8")
        self.send_header("cache-control", "no-store")
        self.send_header("access-control-allow-origin", "*")
        if hdr:
            self.send_header("x-holo-receipt", hdr)
            self.send_header("x-holoio-adapter", "holowire-registry")
            self.send_header("access-control-expose-headers", "x-holo-receipt, x-holoio-adapter")
        self.send_header("content-length", str(len(raw)))
        self.end_headers(); self.wfile.write(raw)

if __name__ == "__main__":
    import threading
    port = int(os.environ.get("HOLOWIRE_REGISTRY_PORT", "17423"))
    threading.Thread(target=_compute_rediscovery_loop, name="compute-rediscovery-24x7", daemon=True).start()
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
