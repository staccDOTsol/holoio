#!/usr/bin/env python3
"""A/B: Decision-8B router vs live Arrow router on the same fresh prompts.

Candidate set: the 16 live ungated Qwen3.5-0.8B specialists served by the ladder
Arrow router. Each category contributes one deterministic fresh prompt generated
with seed 9109. Both routers see the identical prompt; accuracy = chosen category
matches expected. Decision calls carry hr1 receipts.
"""
from __future__ import annotations

import base64
import hashlib
import json
import pathlib
import random
import sys
import time
import urllib.error
import urllib.request

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "scripts"))
import train_hfindex_specialists as T  # noqa: E402

BASE = "https://rpc.holosol.xyz"
KEY = pathlib.Path("/tmp/recovered_key.txt").read_text().strip()
PUB = Ed25519PublicKey.from_public_bytes(bytes.fromhex(json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())["public_key_hex"]))
CATS = ["agent-harness", "alignment-research", "coding", "creative-style", "crypto", "finance",
        "knowledge-citation", "language", "language-fix", "marketing-seo", "multimodal",
        "reasoning-decision", "retrieval-embedding", "science-medical", "security", "structured-output"]
DESC = {
    "agent-harness": "tool calls, agent action planning, harness tasks",
    "alignment-research": "alignment, failure modes, verification arguments",
    "coding": "code generation, programming, exact technical outputs",
    "creative-style": "creative writing in a requested style",
    "crypto": "crypto addresses, amounts, transactions, invariants",
    "finance": "finance arithmetic, rates, invoices, unit calculations",
    "knowledge-citation": "facts, citations, factual grounding",
    "language": "language tasks, translation, tone and style",
    "language-fix": "spelling, grammar, and wording correction",
    "marketing-seo": "marketing copy and SEO slugs",
    "multimodal": "image dimensions, grids, layout descriptions",
    "reasoning-decision": "logic, comparisons, arithmetic reasoning",
    "retrieval-embedding": "vector similarity, retrieval ranking",
    "science-medical": "science and medical questions",
    "security": "security risks, mitigation, policy checks",
    "structured-output": "exact JSON or schema-conformant output",
}


def raw(method: str, path: str, body: dict | None = None, headers: dict | None = None, timeout: int = 120):
    h = {"User-Agent": "holoio-decision-arrow-ab/1", "Accept": "application/json"}
    if body is not None:
        h["Content-Type"] = "application/json"
    if headers:
        h.update(headers)
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()


def verify(hdr: str | None, rawb: bytes) -> bool:
    if not hdr or not hdr.startswith("hr1."):
        return False
    try:
        _, kid, pb64, sb64 = hdr.split(".")
        pad = lambda x: x + "=" * (-len(x) % 4)  # noqa: E731
        PUB.verify(base64.urlsafe_b64decode(pad(sb64)), f"hr1.{kid}.{pb64}".encode())
        rc = json.loads(base64.urlsafe_b64decode(pad(pb64)))
        return rc.get("body") == hashlib.sha256(rawb).hexdigest() and rc.get("slot", 0) > 0
    except Exception:
        return False


def main() -> int:
    ev = {"schema": "holoio/decision-vs-arrow-ab/1", "generated_unix": int(time.time()), "seed": 9109, "candidate_categories": CATS, "rows": []}
    dec_ok = 0; arrow_ok = 0
    for cat in CATS:
        rng = random.Random(9109 + (sum(map(ord, cat)) * 1009))
        prompt, answer = T.gen_example(rng, cat)
        # A: live Arrow router
        t0 = time.time()
        st_a, h_a, b_a = raw("POST", "/holoio/ladder/route", {"prompt": prompt, "top_k": 1}, timeout=60)
        lat_a = round((time.time() - t0) * 1000, 1)
        try:
            ja = json.loads(b_a) if st_a == 200 else {}
        except Exception:
            ja = {}
        chosen_a = str(ja.get("chosen") or "")
        ok_a = chosen_a == cat
        # B: Decision-8B System One route
        t0 = time.time()
        st_d, h_d, b_d = raw("POST", "/holoio/v1/decision/route",
                             {"state": prompt, "candidates": {c: DESC[c] for c in CATS},
                              "instructions": "Which specialist should handle this request?"},
                             {"Authorization": "Bearer " + KEY}, timeout=120)
        lat_d = round((time.time() - t0) * 1000, 1)
        try:
            jd = json.loads(b_d) if st_d == 200 else {}
        except Exception:
            jd = {}
        chosen_d = str(jd.get("choice") or "")
        ok_d = chosen_d == cat and verify(h_d.get("x-holo-receipt"), b_d)
        dec_ok += int(ok_d); arrow_ok += int(ok_a)
        row = {"category": cat, "prompt": prompt[:160], "arrow": {"chosen": chosen_a, "ok_a": ok_a, "method": ja.get("method"), "margin": ja.get("margin"), "status": st_a},
               "decision8b": {"chosen": chosen_d, "ok_d": ok_d, "probabilities": jd.get("decision", {}).get("probabilities"), "status": st_d, "receipt_ok": verify(h_d.get("x-holo-receipt"), b_d)},
               "latency_ms": {"arrow": lat_a, "decision8b": lat_d}}
        ev["rows"].append(row)
        print(json.dumps(row), flush=True)
    n = len(CATS)
    ev["summary"] = {"n": n, "arrow_correct": arrow_ok, "arrow_accuracy": round(arrow_ok / n, 4),
                     "decision8b_correct": dec_ok, "decision8b_accuracy": round(dec_ok / n, 4)}
    ev["all_checks_true"] = (dec_ok >= 1 and all(r["decision8b"]["receipt_ok"] for r in ev["rows"]))
    (ROOT / "results" / "decision_vs_arrow_ab.json").write_text(json.dumps(ev, indent=2) + "\n")
    print("SUMMARY " + json.dumps(ev["summary"]), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
