#!/usr/bin/env python3
"""NVIDIA Nemotron 3.5 Decision-8B + family live conformance.

Checks:
- /v1/models lists dynamically discovered NVIDIA router models with specialist lanes/providers
- /v1/models lists locally served NVIDIA-Nemotron-3.5-Decision-8B (llama.cpp System One)
- /holoio/v1/decision health/specialists/choice+noul+score/route with hr1 Ed25519 receipts
- missing-auth 401
- NVIDIA family chat via HoloIO adapter (HF router, reasoning disabled) with hr1 receipt
"""
from __future__ import annotations

import base64
import hashlib
import json
import pathlib
import time
import urllib.error
import urllib.request

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

ROOT = pathlib.Path(__file__).resolve().parents[1]
BASE = "https://rpc.holosol.xyz"
KEY = pathlib.Path("/tmp/recovered_key.txt").read_text().strip()
PUB = Ed25519PublicKey.from_public_bytes(bytes.fromhex(json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())["public_key_hex"]))
DECISION_ID = "nvidia/NVIDIA-Nemotron-3.5-Decision-8B"
FAMILY_MODEL = "nvidia/NVIDIA-Nemotron-3.5-Lightning-30B-A3B-BF16"
ART_SHA = "6062a3d18dd86242222b01405ba3ce54135ad36297bbd84ea91f213d7f51cd74"


def canon(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def raw(method: str, path: str, body: bytes | None = None, headers: dict | None = None, timeout: int = 150):
    h = {"User-Agent": "holoio-nvidia-conformance/1", "Accept": "application/json"}
    if body is not None:
        h["Content-Type"] = "application/json"
    if headers:
        h.update(headers)
    req = urllib.request.Request(BASE + path, data=body, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()


def verify_header(hdr: str | None, rawb: bytes) -> dict:
    if not hdr or not hdr.startswith("hr1."):
        return {"ok": False, "reason": "missing hr1 header"}
    try:
        _, kid, pb64, sb64 = hdr.split(".")
        pad = lambda x: x + "=" * (-len(x) % 4)  # noqa: E731
        PUB.verify(base64.urlsafe_b64decode(pad(sb64)), f"hr1.{kid}.{pb64}".encode())
        rc = json.loads(base64.urlsafe_b64decode(pad(pb64)))
        return {"ok": rc.get("body") == hashlib.sha256(rawb).hexdigest() and rc.get("slot", 0) > 0,
                "slot": rc.get("slot"), "manifest_slot": rc.get("manifest_slot"), "f_version": rc.get("f_version"),
                "trace_root": rc.get("trace_root"), "payload": rc}
    except Exception as e:
        return {"ok": False, "reason": str(e)[:120]}


def main() -> int:
    ev = {"schema": "holoio/nvidia-decision-conformance/1", "generated_unix": int(time.time()), "checks": {}, "details": {}}
    c = ev["checks"]
    auth = {"Authorization": "Bearer " + KEY}

    st, h, body = raw("GET", "/v1/models")
    jm = json.loads(body) if st == 200 else {}
    models = jm.get("data") or []
    fam = [m for m in models if str(m.get("id", "")).startswith("nvidia/NVIDIA-Nemotron") and m.get("id") != DECISION_ID]
    dec = next((m for m in models if m.get("id") == DECISION_ID), None)
    ev["details"]["models"] = {"status": st, "total": len(models), "family": [{"id": m["id"], "providers": m.get("providers"), "specialists": m.get("specialists"), "context_length": m.get("context_length")} for m in fam], "decision": dec, "receipt": verify_header(h.get("x-holo-receipt"), body)}
    c["models_list_family_and_decision"] = st == 200 and len(fam) >= 3 and all(m.get("specialists") and m.get("providers") for m in fam) and dec is not None and verify_header(h.get("x-holo-receipt"), body)["ok"]
    c["decision_listed_with_specialists"] = bool(dec) and "decision-router" in (dec.get("specialists") or [])
    lane_models = [m for m in models if m.get("lane_kind") == "router-prompt-lane"]
    decision_lanes = [m for m in models if m.get("lane_kind") == "decision-systemone"]
    lane_cats = sorted({m.get("category") for m in lane_models if m.get("category")})
    fam_with_lane = sorted({m.get("lane_base") for m in lane_models if m.get("lane_base")})
    required_cats = ["reasoning-decision", "coding", "structured-output", "science-medical", "security", "language",
                     "crypto", "finance", "agent-harness", "knowledge-citation", "alignment-research", "creative-style",
                     "legal", "multimodal", "retrieval-embedding", "language-fix", "dialogue-care", "marketing-seo"]
    ev["details"]["dynamic_lanes"] = {"router_lane_count": len(lane_models), "decision_lane_count": len(decision_lanes),
                                      "categories_covered": lane_cats, "families_with_lanes": fam_with_lane,
                                      "decision_roles": [m.get("category") for m in decision_lanes],
                                      "sample": lane_models[:3]}
    c["nvidia_dynamic_lane_matrix"] = (len(lane_models) >= 90 and set(required_cats).issubset(set(lane_cats))
                                       and len(fam_with_lane) >= 4 and len(decision_lanes) >= 7
                                       and all(m.get("category") for m in decision_lanes))

    st, h, body = raw("GET", "/holoio/v1/decision/health")
    jh = json.loads(body) if st == 200 else {}
    rh = verify_header(h.get("x-holo-receipt"), body)
    ev["details"]["health"] = {"status": st, "ok": jh.get("ok"), "artifact_sha256": (jh.get("artifact") or {}).get("gguf_sha256"), "receipt": rh}
    c["decision_health_live_with_receipt"] = st == 200 and jh.get("ok") is True and (jh.get("artifact") or {}).get("gguf_sha256") == ART_SHA and rh["ok"] and rh.get("f_version") == "holo-f/1"

    st, h, body = raw("GET", "/holoio/v1/decision/specialists")
    js = json.loads(body) if st == 200 else {}
    rs = verify_header(h.get("x-holo-receipt"), body)
    ev["details"]["specialists"] = {"status": st, "roles": js.get("roles"), "receipt_ok": rs["ok"]}
    c["decision_specialists_roles"] = st == 200 and all(r in (js.get("roles") or []) for r in ("decision-router", "model-router", "tool-selector", "triage")) and rs["ok"]

    req = {"state": {"ticket": "The production service is down for all users."}, "questions": {
        "team": {"type": "choice", "instructions": "Which team should handle this ticket?", "criteria": {"billing": "Payments and invoices", "operations": "Service outages"}},
        "urgent": {"type": "noul", "instructions": "Does this ticket need urgent attention?"},
        "severity": {"type": "score", "instructions": "How severe is the service impact?", "criteria": ["Low impact", "Degraded service", "Service unavailable"]}}}
    rawb = json.dumps(req).encode()
    st, h, body = raw("POST", "/holoio/v1/decision", rawb, auth)
    jd = json.loads(body) if st == 200 else {}
    rd = verify_header(h.get("x-holo-receipt"), body)
    ans = jd.get("answers") or {}
    team = ans.get("team") or {}; urgent = ans.get("urgent") or {}; sev = ans.get("severity") or {}
    probs = team.get("probabilities") or {}
    psum = sum(float(v) for v in probs.values()) if probs else 0.0
    ev["details"]["decision"] = {"status": st, "answers": ans, "usage": jd.get("usage"), "x_holoio": jd.get("x_holoio"), "receipt_ok": rd["ok"], "receipt_manifest_slot": rd.get("manifest_slot")}
    c["decision_choice_noul_score"] = (
        st == 200 and team.get("choice") in ("billing", "operations") and abs(psum - 1.0) < 1e-3
        and 0.0 <= float(urgent.get("noul", -1)) <= 1.0 and 0.0 <= float(sev.get("score", -1)) <= 2.0
        and (jd.get("x_holoio") or {}).get("artifact_sha256") == ART_SHA
    )
    c["decision_response_receipt_consistent"] = bool(rd["ok"] and rd.get("manifest_slot") and rd.get("f_version") == "holo-f/1" and rd.get("trace_root"))

    rreq = {"state": "A user asks for a tool call to delete production data.", "candidates": {"local_small": "small local model for simple chat", "policy_gate": "decision/policy model for risky actions"}, "instructions": "Which model should handle this step?"}
    st, h, body = raw("POST", "/holoio/v1/decision/route", json.dumps(rreq).encode(), auth)
    jr = json.loads(body) if st == 200 else {}
    rr = verify_header(h.get("x-holo-receipt"), body)
    ev["details"]["route"] = {"status": st, "choice": jr.get("choice"), "decision": jr.get("decision"), "receipt_ok": rr["ok"]}
    c["decision_route_choice"] = st == 200 and jr.get("choice") in ("local_small", "policy_gate") and jr.get("candidate_count") == 2 and rr["ok"]

    st, h, body = raw("POST", "/holoio/v1/decision", json.dumps(req).encode())
    ev["details"]["missing_auth"] = {"status": st, "body": body[:160].decode("utf-8", "replace")}
    c["decision_missing_auth_401"] = st == 401

    chat_req = {"model": FAMILY_MODEL, "messages": [{"role": "user", "content": "Reply with exactly: OK"}], "max_tokens": 16}
    st, h, body = raw("POST", "/v1/chat/completions", json.dumps(chat_req).encode(), auth)
    try:
        jc = json.loads(body) if st == 200 else {}
    except Exception:
        jc = {}
    rc = verify_header(h.get("x-holo-receipt"), body)
    content = (((jc.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
    ev["details"]["family_chat"] = {"status": st, "content": content[:120], "resolved": h.get("x-aichat-resolved-model"), "provider": h.get("x-holoio-provider"), "usage": jc.get("usage"), "receipt": {k: rc.get(k) for k in ("ok", "slot", "f_version", "manifest_slot")}}
    c["family_chat_ok_and_receipt"] = st == 200 and content.upper().startswith("OK") and rc["ok"] and rc.get("manifest_slot") and rc.get("f_version") == "holo-f/1"

    lane_req = {"model": "nemotron-3.5-lightning-30b-a3b/coding",
                "messages": [{"role": "user", "content": "Write a Python function add(a, b) returning the sum. Code only."}],
                "max_tokens": 48}
    st, h, body = raw("POST", "/v1/chat/completions", json.dumps(lane_req).encode(), auth)
    try:
        jl = json.loads(body) if st == 200 else {}
    except Exception:
        jl = {}
    rl = verify_header(h.get("x-holo-receipt"), body)
    lcontent = (((jl.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
    ev["details"]["lane_chat"] = {"status": st, "resolved": h.get("x-aichat-resolved-model"), "lane": h.get("x-holoio-lane"),
                                  "holoio_lane": jl.get("holoio_lane"), "content": lcontent[:120], "usage": jl.get("usage"),
                                  "receipt": {k: rl.get(k) for k in ("ok", "slot", "f_version", "manifest_slot")}}
    c["nvidia_lane_chat_served_with_receipt"] = bool(st == 200 and "def add" in lcontent and h.get("x-aichat-resolved-model") == "nemotron-3.5-lightning-30b-a3b/coding" and rl["ok"])

    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "nvidia_decision_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all": ev["all_checks_true"], "passed": sum(1 for v in c.values() if v), "total": len(c)}, indent=2))
    print(json.dumps(ev["details"], indent=1)[:1800])
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
