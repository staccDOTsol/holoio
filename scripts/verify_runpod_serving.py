#!/usr/bin/env python3
"""Probe RunPod HoloIO ladder + specialist serving pods and save evidence JSON."""
from __future__ import annotations
import argparse, json, pathlib, sys, time, urllib.request, urllib.error

CHECK_RUN = [
    ("holoio-3", "echo", "000102030405060708090a0b0c0d0e0f"),
    ("holoio-4", "echo", "000102030405060708090a0b0c0d0e0f"),
    ("holoio-3", "ctx", "61010203046b02050607" + "61"),
    ("holoio-4", "ctx", "61010203046b02050607" + "61"),
]
CHECK_SPEC = [
    ("structured-output", "Return compact JSON with keys seed and ok. seed is 42, ok is true. Answer with JSON only.", '{"seed":42,"ok":true}'),
    ("coding", "What is the output of this Python expression? Answer only the output:\nlen('alpha')", "5"),
]


def req_json(url, payload=None, timeout=30):
    data = None if payload is None else json.dumps(payload).encode()
    headers = {"Content-Type": "application/json", "User-Agent": "holoio-verify/1"}
    r = urllib.request.Request(url, data=data, headers=headers, method="POST" if payload is not None else "GET")
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", action="append", required=True, help="https://<podid>-19123.proxy.runpod.net")
    ap.add_argument("--out", default=str(pathlib.Path(__file__).resolve().parents[1] / "results" / "runpod_serving.json"))
    a = ap.parse_args()
    t0 = time.time()
    bases = [b.rstrip("/") for b in a.base]
    checks = []
    per_base = {}
    outputs_by_task = {}
    for base in bases:
        rec = {"base": base, "checks": {}}
        st, health = req_json(base + "/health")
        rec["checks"]["health_ok"] = st == 200 and health.get("ok") is True
        rec["health"] = health
        st, models = req_json(base + "/models")
        holo = {m["name"]: m for m in models.get("holoio", [])}
        specs = {s["category"]: s for s in models.get("specialists", [])}
        rec["checks"]["models_holoio3"] = "holoio-3" in holo and bool(holo["holoio-3"].get("model_sha"))
        rec["checks"]["models_holoio4"] = "holoio-4" in holo and bool(holo["holoio-4"].get("model_sha"))
        rec["checks"]["specialists_10"] = len(specs) == 10 and all(s.get("improved") for s in specs.values())
        rec["models"] = {"holoio": holo, "specialist_categories": sorted(specs)}
        rec["run"] = {}
        for model, task, src_hex in CHECK_RUN:
            st, res = req_json(base + "/run", {"model": model, "task": task, "src_hex": src_hex})
            key = f"{task}:{model}"
            outputs_by_task.setdefault(key, []).append((base, st, res.get("output_hex"), res.get("model_sha"), res.get("rung"), res.get("error")))
            rec["run"][key] = {"status": st, "model": res.get("model"), "rung": res.get("rung"), "output_hex": res.get("output_hex"), "output_sha": res.get("output_sha"), "model_sha": res.get("model_sha"), "error": res.get("error")}
        rec["specialists"] = {}
        for cat, prompt, want in CHECK_SPEC:
            st, res = req_json(base + "/specialist", {"specialist": cat, "prompt": prompt, "max_new_tokens": 32})
            got = (res.get("output") or "").strip()
            rec["specialists"][cat] = {"status": st, "output": got, "want": want, "exact": got.lower() == want.lower(), "adapter_sha256": res.get("adapter_sha256"), "error": res.get("error")}
        per_base[base] = rec
    # global checks
    for key, arr in outputs_by_task.items():
        ok_all = all(st == 200 and out for _, st, out, _, _, _ in arr)
        if ok_all and len(arr) > 1:
            ok_all = len(set(out for _, _, out, _, _, _ in arr)) == 1
        checks.append({"check": f"run {key}", "ok": ok_all, "outputs": [{"base": b, "status": st, "output_hex": o, "rung": r, "error": e} for b, st, o, _, r, e in arr]})
    for base, rec in per_base.items():
        for k in ("health_ok", "models_holoio3", "models_holoio4", "specialists_10"):
            checks.append({"check": f"{base} {k}", "ok": bool(rec["checks"].get(k)), "detail": rec["checks"].get(k)})
        for key, r in rec["run"].items():
            checks.append({"check": f"{base} run {key}", "ok": r["status"] == 200 and bool(r["output_hex"]) and r["rung"] in ("holoio-3", "holoio-4"), "detail": r})
        for cat, r in rec["specialists"].items():
            checks.append({"check": f"{base} specialist {cat} exact", "ok": r["status"] == 200 and r["exact"], "detail": r})
    out = {"schema": "holoio/runpod_serving/1", "generated_at_unix": int(time.time()), "elapsed_s": round(time.time() - t0, 1), "bases": bases, "per_base": per_base, "checks": checks, "all_checks_true": all(c["ok"] for c in checks)}
    pathlib.Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    pathlib.Path(a.out).write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps({"ok": out["all_checks_true"], "checks": len(checks), "failed": [c for c in checks if not c["ok"]][:5], "out": a.out}, indent=2))
    return 0 if out["all_checks_true"] else 1


if __name__ == "__main__":
    sys.exit(main())
