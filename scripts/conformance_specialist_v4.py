#!/usr/bin/env python3
"""Seed 8403 variant specialist fleet live conformance: all 18 qwen3.5-0.8b/<cat>@s8403 variants."""
from __future__ import annotations
import json, pathlib, time, urllib.request, urllib.error
ROOT = pathlib.Path(__file__).resolve().parents[1]
BASE = "https://rpc.holosol.xyz"
CATS = ["reasoning-decision", "coding", "structured-output", "science-medical", "security", "language",
        "crypto", "finance", "agent-harness", "knowledge-citation", "alignment-research", "creative-style",
        "legal", "multimodal", "retrieval-embedding", "language-fix", "dialogue-care", "marketing-seo"]
def raw(method, url, body=None, timeout=90):
    h = {"User-Agent": "holoio-specialist-v4-conformance/1"}
    if body is not None: h["Content-Type"] = "application/json"
    req = urllib.request.Request(url if url.startswith("http") else BASE + url, data=body, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r: return r.status, r.read()
    except urllib.error.HTTPError as e: return e.code, e.read()
    except Exception as e: return 0, str(e).encode()
def main():
    ev = {"schema": "holoio/specialist-v4-conformance/1", "generated_unix": int(time.time()), "checks": {}, "details": {}}
    c = ev["checks"]
    st, b = raw("GET", "/v1/models")
    jm = json.loads(b) if st == 200 else {}
    models = jm.get("data") or []
    variants = {m["id"]: m for m in models if str(m.get("id", "")).startswith("qwen3.5-0.8b/") and "@s8403" in str(m.get("id", ""))}
    ev["details"]["registry"] = {"total_models": len(models), "variants": sorted(variants.keys())}
    c["registry_has_18_variants"] = len(variants) == 18 and all("qwen3.5-0.8b/" + cat + "@s8403" in variants for cat in CATS)
    results = []; ok = 0
    for cat in CATS:
        entry = variants.get("qwen3.5-0.8b/" + cat + "@s8403") or {}
        ep = entry.get("endpoint") or (BASE + "/holoio/ladder/specialist")
        st2, b2 = raw("POST", ep, json.dumps({"specialist": cat + "@s8403", "prompt": "Reply with one word: ready", "max_new_tokens": 8}).encode())
        try: j2 = json.loads(b2) if st2 == 200 else {}
        except Exception: j2 = {}
        good = st2 == 200 and bool(str(j2.get("output") or "").strip()) and j2.get("category") == cat + "@s8403" and len(str(j2.get("adapter_sha256") or "")) == 64
        ok += int(good)
        results.append({"category": cat + "@s8403", "status": st2, "ok": good, "output": str(j2.get("output") or "")[:40], "adapter_sha256": j2.get("adapter_sha256")})
    ev["details"]["variants"] = results
    c["all_18_variants_answer_live"] = ok == 18
    c["all_18_report_adapter_sha"] = all(len(str(r.get("adapter_sha256") or "")) == 64 for r in results)
    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "specialist_v4_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all": ev["all_checks_true"], "ok": ok}, indent=2))
    print(json.dumps([{"cat": r["category"], "out": r["output"]} for r in results[:8]], indent=1)[:800])
    return 0 if ev["all_checks_true"] else 1
if __name__ == "__main__":
    raise SystemExit(main())
