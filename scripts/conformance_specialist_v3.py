#!/usr/bin/env python3
"""Additional per-hfindex-category specialist fleet (seed 8402, 18 categories) live conformance."""
from __future__ import annotations

import json
import pathlib
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
BASE = "https://rpc.holosol.xyz"
ALL_CATS = ["reasoning-decision", "coding", "structured-output", "science-medical", "security", "language",
            "crypto", "finance", "agent-harness", "knowledge-citation", "alignment-research", "creative-style",
            "legal", "multimodal", "retrieval-embedding", "language-fix", "dialogue-care", "marketing-seo"]
NEW_CATS = ["language-fix", "dialogue-care", "marketing-seo"]
PROMPTS = {
    "language-fix": "Fix the spelling of this word: recieve. Answer with the corrected word only.",
    "dialogue-care": "User says: I feel tired. Reply with exactly CARE-tired and nothing else.",
    "marketing-seo": "Write a one-word SEO slug for cipher aimed at builders. Answer with cipher-builders only.",
}


def raw(method: str, url: str, body: bytes | None = None, timeout: int = 120):
    h = {"User-Agent": "holoio-specialist-v3-conformance/1"}
    if body is not None:
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url if url.startswith("http") else BASE + url, data=body, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()
    except Exception as e:
        return 0, {}, str(e).encode()


def main() -> int:
    ev = {"schema": "holoio/specialist-v3-conformance/1", "generated_unix": int(time.time()), "checks": {}, "details": {}}
    c = ev["checks"]
    st, h, body = raw("GET", "/v1/models")
    jm = json.loads(body) if st == 200 else {}
    models = jm.get("data") or []
    q35 = {m["id"]: m for m in models if str(m.get("id", "")).startswith("qwen3.5-0.8b/")}
    ev["details"]["registry"] = {"status": st, "total_models": len(models), "qwen35_specialists": len(q35), "ids": sorted(q35.keys())}
    c["registry_has_18_qwen35_specialists"] = len(q35) >= 18 and all("qwen3.5-0.8b/" + cat in q35 for cat in ALL_CATS)
    c["new_categories_listed"] = all("qwen3.5-0.8b/" + cat in q35 for cat in NEW_CATS)
    results = []
    for cat in NEW_CATS:
        entry = q35.get("qwen3.5-0.8b/" + cat) or {}
        ep = entry.get("endpoint") or (BASE + "/holoio/ladder/specialist")
        st2, h2, b2 = raw("POST", ep, json.dumps({"specialist": cat, "prompt": PROMPTS[cat], "max_new_tokens": 16}).encode())
        try:
            j2 = json.loads(b2) if st2 == 200 else {}
        except Exception:
            j2 = {}
        results.append({"category": cat, "status": st2, "ok": st2 == 200 and bool(str(j2.get("output") or "").strip()),
                        "output": str(j2.get("output") or "")[:90], "adapter_sha256": j2.get("adapter_sha256"),
                        "improved": j2.get("improved"), "eval_base": j2.get("eval_base"), "eval_after": j2.get("eval_after")})
    ev["details"]["new_specialists"] = results
    c["new_specialists_answer_live"] = all(r["ok"] for r in results)
    c["new_specialists_report_adapter_sha"] = all(len(str(r.get("adapter_sha256") or "")) == 64 for r in results)
    # training summary check
    summ_path = ROOT / "results" / "specialist_v3_summary.json"
    if summ_path.exists():
        sm = json.loads(summ_path.read_text())
        ev["details"]["training_summary"] = {"base": sm.get("base"), "total": sm.get("total"), "improved_count": sm.get("improved_count"),
                                              "categories": sm.get("categories"), "seed": sm.get("seed")}
        c["training_covered_18_categories"] = bool(sm.get("total") == 18 and len(sm.get("categories") or []) == 18 and sm.get("improved_count", 0) >= 16)
    else:
        c["training_covered_18_categories"] = False
    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "specialist_v3_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all": ev["all_checks_true"], "qwen35_specialists": len(q35)}, indent=2))
    print(json.dumps(results, indent=1)[:1200])
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
