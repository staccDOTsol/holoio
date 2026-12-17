#!/usr/bin/env python3
"""Availability-driven HoloWire registry.

Probes configured live serving sources and emits /v1/models + manifest from
whatever actually answers. Nothing is listed unless its probe passes. Source
list comes from /etc/holowire/sources.json when present (or HOLOWIRE_SOURCES).
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json, os, time, urllib.request, urllib.error, hashlib, socket, pathlib, sys, base64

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
        if path != "/holoio/v1/cairns":
            return self._send(404, {"error": "not found"})
        try:
            n = int(self.headers.get("content-length", "0"))
            body = json.loads(self.rfile.read(n)) if 0 < n <= 262144 else {}
        except Exception as e:
            return self._send(400, {"ok": False, "error": "bad json: " + str(e)})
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
    port = int(os.environ.get("HOLOWIRE_REGISTRY_PORT", "17423"))
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
