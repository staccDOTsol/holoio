#!/usr/bin/env python3
"""Qwen4-35B-A3B 15-specialist matrix live conformance.

Checks registry lists all 15 qwen4-35b-a3b/<category> specialists and that each
specialist endpoint answers a smoke prompt with adapter sha + eval metadata.
"""
from __future__ import annotations

import json
import pathlib
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
BASE = "https://rpc.holosol.xyz"
CATEGORIES = ["agent-harness", "alignment-research", "coding", "creative-style", "crypto", "finance",
              "knowledge-citation", "language", "legal", "multimodal", "reasoning-decision",
              "retrieval-embedding", "science-medical", "security", "structured-output"]
PROMPTS = {
    "coding": "Write a Python function add(a,b). Answer with code only.",
    "structured-output": "Return exactly JSON {\"ok\":true}.",
    "finance": "What is 12 + 30? Answer with the number only.",
    "reasoning-decision": "Which is larger, 17 or 9? Answer with the number only.",
}


def raw(method: str, path: str, body: bytes | None = None, headers: dict | None = None, timeout: int = 90):
    h = {"User-Agent": "holoio-qwen4-matrix-conformance/1"}
    if body is not None:
        h["Content-Type"] = "application/json"
    if headers:
        h.update(headers)
    req = urllib.request.Request(path if path.startswith("http") else BASE + path, data=body, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()
    except Exception as e:
        return 0, {}, str(e).encode()


def main() -> int:
    ev = {"schema": "holoio/qwen4-matrix-conformance/1", "generated_unix": int(time.time()), "checks": {}, "details": {}}
    c = ev["checks"]
    st, h, body = raw("GET", "/v1/models")
    try:
        jm = json.loads(body) if st == 200 else {}
    except Exception:
        jm = {}
    models = jm.get("data") or []
    entries = {m["id"]: m for m in models if str(m.get("id", "")).startswith("qwen4-35b-a3b/")}
    ev["details"]["registry"] = {"status": st, "total_models": len(models), "qwen4_entries": len(entries),
                                 "ids": sorted(entries.keys())}
    c["registry_lists_15_qwen4_specialists"] = len(entries) == 15 and all("qwen4-35b-a3b/" + cat in entries for cat in CATEGORIES)

    results = []
    ok_count = 0
    for cat in CATEGORIES:
        entry = entries.get("qwen4-35b-a3b/" + cat)
        ep = (entry or {}).get("endpoint") or (BASE + "/holoio/qwen4/specialist")
        prompt = PROMPTS.get(cat, f"In one short sentence, act as a {cat} specialist and say ready.")
        req = json.dumps({"specialist": cat, "prompt": prompt, "max_new_tokens": 16}).encode()
        st2, h2, b2 = raw("POST", ep, req, timeout=120)
        try:
            j2 = json.loads(b2) if st2 == 200 else {}
        except Exception:
            j2 = {}
        text = str(j2.get("output") or "")
        good = st2 == 200 and bool(text.strip()) and j2.get("category") == cat and len(str(j2.get("adapter_sha256") or "")) == 64
        if good:
            ok_count += 1
        results.append({"category": cat, "status": st2, "ok": good, "output": text[:80],
                        "adapter_sha256": (j2.get("adapter_sha256") or "")[:16], "improved": j2.get("improved"),
                        "eval_base": j2.get("eval_base"), "eval_after": j2.get("eval_after")})
    ev["details"]["specialists"] = results
    c["all_15_specialists_answer_live"] = ok_count == 15
    c["all_15_report_adapter_sha"] = all(len(str(r.get("adapter_sha256") or "")) == 16 and r["adapter_sha256"] != "0" * 16 for r in results)
    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "qwen4_matrix_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all": ev["all_checks_true"], "ok_specialists": ok_count, "qwen4_registry_entries": len(entries)}, indent=2))
    print(json.dumps([{"cat": r["category"], "ok": r["ok"], "out": r["output"][:40]} for r in results], indent=1)[:1800])
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
