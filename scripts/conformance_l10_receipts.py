#!/usr/bin/env python3
"""L10 stranger-verifiable hr1 Ed25519 receipt conformance across served answer paths.

Covers:
- aichat.fyi edge: live pubkey endpoint pinned to docs/AICHAT_EDGE_PUBKEY.json; chat JSON + SSE receipts verified with Ed25519.
- rpc.holosol.xyz holo-gw: live pubkey pinned to docs/HOLOIO1_PUBKEY.json; chat JSON + SSE, decision, ladder specialist,
  local-chat and local-chat-abliterated answer receipts verified with Ed25519 and receipt hash/trace checks.

A stranger can run this script with only the pinned public keys and public endpoints.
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
KEY = pathlib.Path("/tmp/recovered_key.txt").read_text().strip()
AICHAT = "https://aichat.fyi"
RPC = "https://rpc.holosol.xyz"
BROWSER_UA = "Mozilla/5.0 (holoio-l10-conformance/1)"
RPC_UA = "holoio-l10-conformance/1"
PAD = lambda x: x + "=" * (-len(x) % 4)  # noqa: E731


def raw_request(url: str, method: str = "GET", body: bytes | None = None, headers: dict | None = None, timeout: int = 90):
    h = {"User-Agent": RPC_UA, "Accept": "application/json, text/event-stream"}
    if body is not None:
        h["Content-Type"] = "application/json"
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=body, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()
    except Exception as e:
        return 0, {}, str(e).encode()


def verify_receipt(hdr: str | None, raw: bytes, pub: Ed25519PublicKey, expected_kid: str) -> dict:
    out = {"ok": False, "reason": None}
    if not hdr:
        out["reason"] = "missing receipt"
        return out
    if not hdr.startswith("hr1."):
        out["reason"] = "not hr1"
        return out
    parts = hdr.split(".")
    if len(parts) != 4:
        out["reason"] = "receipt parts != 4"
        return out
    _, kid, pb64, sb64 = parts
    try:
        payload = json.loads(base64.urlsafe_b64decode(PAD(pb64)))
        sig = base64.urlsafe_b64decode(PAD(sb64))
        pub.verify(sig, f"hr1.{kid}.{pb64}".encode("ascii"))
        body_ok = payload.get("body") == hashlib.sha256(raw).hexdigest()
        out.update({
            "ok": True,
            "kid": kid,
            "kid_ok": kid == expected_kid,
            "sig_len": len(sig),
            "sig_ok": True,
            "body_ok": body_ok,
            "slot": payload.get("slot"),
            "f_version": payload.get("f_version") or payload.get("f"),
            "manifest_slot": payload.get("manifest_slot"),
            "model_sha": payload.get("model_sha"),
            "adapter": payload.get("adapter"),
            "seed": payload.get("seed"),
            "sig_alg": payload.get("sig_alg"),
            "trace_root": payload.get("trace_root"),
            "payload": payload,
        })
    except Exception as e:
        out["reason"] = f"{type(e).__name__}: {str(e)[:120]}"
    return out


def trace_root_ok(payload: dict) -> bool:
    try:
        canon = json.dumps({
            "f": payload["f_version"], "input_sha": payload["input_sha"],
            "manifest_slot": payload["manifest_slot"], "model_sha": payload["model_sha"],
            "output_sha": payload["output_sha"], "seed": payload["seed"], "slot": payload["slot"],
        }, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        return hashlib.sha256(canon).hexdigest() == payload.get("trace_root")
    except Exception:
        return False


def holo_gw_receipt_ok(r: dict) -> bool:
    return bool(
        r.get("ok") and r.get("kid_ok") and r.get("body_ok") and r.get("sig_alg") == "ed25519"
        and int(r.get("slot") or 0) > 0 and r.get("f_version") == "holo-f/1"
        and int(r.get("manifest_slot") or 0) > 0 and r.get("trace_root") and trace_root_ok(r.get("payload") or {})
    )


def aichat_edge_receipt_ok(r: dict) -> bool:
    return bool(
        r.get("ok") and r.get("kid_ok") and r.get("body_ok") and r.get("sig_alg") == "ed25519"
        and int(r.get("slot") or 0) > 0 and r.get("f_version") == "holo-f/1"
        and r.get("adapter") == "aichat-edge" and r.get("sig_len") == 64
    )


def summarize(r: dict) -> dict:
    keep = ("ok", "kid", "kid_ok", "sig_alg", "sig_len", "sig_ok", "body_ok", "slot", "f_version",
            "manifest_slot", "model_sha", "adapter", "seed", "reason")
    return {k: r.get(k) for k in keep if k in r}


def main() -> int:
    ev = {
        "schema": "holoio/l10-stranger-receipts-conformance/1",
        "generated_unix": int(time.time()),
        "keys": {},
        "checks": {},
        "details": {},
    }
    c = ev["checks"]

    pinned_gw = json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())
    pinned_edge = json.loads((ROOT / "docs" / "AICHAT_EDGE_PUBKEY.json").read_text())

    st, _h, b = raw_request(AICHAT + "/.well-known/holoio-pubkey.json", headers={"User-Agent": BROWSER_UA})
    try:
        live_edge = json.loads(b) if st == 200 else {}
    except Exception:
        live_edge = {}
    edge_hex = str(live_edge.get("public_key_hex") or "")
    gw_hex = str(pinned_gw.get("public_key_hex") or "")
    edge_ok = (st == 200 and live_edge.get("alg") == "ed25519" and live_edge.get("key_id") == "aichat-edge"
               and edge_hex == pinned_edge.get("public_key_hex"))
    c["aichat_pubkey_live_matches_pinned_ed25519"] = bool(edge_ok)
    ev["keys"]["aichat_edge"] = {
        "url": AICHAT + "/.well-known/holoio-pubkey.json", "status": st,
        "key_id": live_edge.get("key_id"), "alg": live_edge.get("alg"),
        "live_public_key_hex": edge_hex, "pinned_public_key_hex": pinned_edge.get("public_key_hex"),
        "matches_pinned": bool(edge_ok),
    }

    st, _h, b = raw_request(RPC + "/holoio/v1/pubkey")
    try:
        live_gw = json.loads(b) if st == 200 else {}
    except Exception:
        live_gw = {}
    gw_ok = (st == 200 and live_gw.get("alg") == "ed25519" and live_gw.get("key_id") == "holo-gw"
             and str(live_gw.get("public_key_hex") or "") == gw_hex)
    c["rpc_pubkey_live_matches_pinned_ed25519"] = bool(gw_ok)
    ev["keys"]["holo_gw"] = {
        "url": RPC + "/holoio/v1/pubkey", "status": st,
        "key_id": live_gw.get("key_id"), "alg": live_gw.get("alg"),
        "live_public_key_hex": str(live_gw.get("public_key_hex") or ""),
        "pinned_public_key_hex": gw_hex, "matches_pinned": bool(gw_ok),
    }

    edge_pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(pinned_edge["public_key_hex"]))
    gw_pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(gw_hex))

    # --- aichat.fyi edge answers (Ed25519 signed over exact response bytes) ---
    chat_body = {"model": "Qwen/Qwen3.5-0.8B", "messages": [{"role": "user", "content": "Reply with one word: hello"}], "max_tokens": 8}
    bj = json.dumps(chat_body).encode()
    st, h, raw = raw_request(AICHAT + "/v1/chat/completions", "POST", bj,
                             {"User-Agent": BROWSER_UA, "X-Holosol-Session": KEY})
    rr = verify_receipt(h.get("x-holo-receipt"), raw, edge_pub, "aichat-edge")
    try:
        j = json.loads(raw)
    except Exception:
        j = {}
    edge_json_ok = bool(st == 200 and aichat_edge_receipt_ok(rr) and (((j.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip())
    c["aichat_chat_json_ed25519_receipt"] = edge_json_ok
    ev["details"]["aichat_chat_json"] = {
        "status": st, "resolved": h.get("x-aichat-resolved-model"), "receipt_ok": edge_json_ok,
        "receipt": summarize(rr), "body_sha256": hashlib.sha256(raw).hexdigest(),
        "adapter_ok": rr.get("adapter") == "aichat-edge",
    }

    sbody = dict(chat_body); sbody["stream"] = True
    st, h, raw = raw_request(AICHAT + "/v1/chat/completions", "POST", json.dumps(sbody).encode(),
                             {"User-Agent": BROWSER_UA, "X-Holosol-Session": KEY})
    rr = verify_receipt(h.get("x-holo-receipt"), raw, edge_pub, "aichat-edge")
    edge_sse_ok = bool(st == 200 and aichat_edge_receipt_ok(rr) and b"data: [DONE]" in raw)
    c["aichat_chat_sse_ed25519_receipt"] = edge_sse_ok
    ev["details"]["aichat_chat_sse"] = {
        "status": st, "resolved": h.get("x-aichat-resolved-model"), "receipt_ok": edge_sse_ok,
        "receipt": summarize(rr), "contains_done": b"data: [DONE]" in raw,
        "body_sha256": hashlib.sha256(raw).hexdigest(),
    }

    # --- rpc.holosol.xyz holo-gw answers ---
    st, h, raw = raw_request(RPC + "/v1/chat/completions", "POST", bj, {"Authorization": "Bearer " + KEY})
    rr = verify_receipt(h.get("x-holo-receipt"), raw, gw_pub, "holo-gw")
    rpc_chat_ok = bool(st == 200 and holo_gw_receipt_ok(rr) and rr.get("adapter") == "Qwen/Qwen3.5-0.8B")
    c["rpc_chat_json_holo_gw_ed25519_receipt"] = rpc_chat_ok
    ev["details"]["rpc_chat_json"] = {
        "status": st, "resolved": h.get("x-aichat-resolved-model"), "receipt_ok": rpc_chat_ok,
        "receipt": summarize(rr), "trace_root_ok": trace_root_ok(rr.get("payload") or {}),
    }

    st, h, raw = raw_request(RPC + "/v1/chat/completions", "POST", json.dumps(sbody).encode(),
                             {"Authorization": "Bearer " + KEY})
    rr = verify_receipt(h.get("x-holo-receipt"), raw, gw_pub, "holo-gw")
    rpc_sse_ok = bool(st == 200 and holo_gw_receipt_ok(rr) and b"data: [DONE]" in raw)
    c["rpc_chat_sse_holo_gw_ed25519_receipt"] = rpc_sse_ok
    ev["details"]["rpc_chat_sse"] = {
        "status": st, "receipt_ok": rpc_sse_ok, "receipt": summarize(rr),
        "trace_root_ok": trace_root_ok(rr.get("payload") or {}), "contains_done": b"data: [DONE]" in raw,
    }

    dbody = {"state": "A user asks for a tool call to delete production data.",
             "candidates": {"local_small": "small local model for simple chat", "policy_gate": "decision/policy model for risky actions"},
             "instructions": "Which model should handle this step?"}
    st, h, raw = raw_request(RPC + "/holoio/v1/decision/route", "POST", json.dumps(dbody).encode(),
                             {"Authorization": "Bearer " + KEY})
    rr = verify_receipt(h.get("x-holo-receipt"), raw, gw_pub, "holo-gw")
    dec_ok = bool(st == 200 and holo_gw_receipt_ok(rr))
    c["rpc_decision_holo_gw_ed25519_receipt"] = dec_ok
    ev["details"]["rpc_decision_route"] = {
        "status": st, "receipt_ok": dec_ok, "receipt": summarize(rr),
        "adapter": rr.get("adapter"), "trace_root_ok": trace_root_ok(rr.get("payload") or {}),
    }

    lbody = {"specialist": "coding@s8403", "prompt": "Reply with one word: ready", "max_new_tokens": 8}
    st, h, raw = raw_request(RPC + "/holoio/ladder/specialist", "POST", json.dumps(lbody).encode())
    rr = verify_receipt(h.get("x-holo-receipt"), raw, gw_pub, "holo-gw")
    try:
        lj = json.loads(raw)
    except Exception:
        lj = {}
    ladder_ok = bool(st == 200 and holo_gw_receipt_ok(rr) and lj.get("output")
                     and rr.get("adapter") == "qwen3.5-0.8b/coding@s8403"
                     and rr.get("model_sha") == lj.get("adapter_sha256"))
    c["rpc_ladder_specialist_holo_gw_ed25519_receipt"] = ladder_ok
    ev["details"]["rpc_ladder_specialist"] = {
        "status": st, "receipt_ok": ladder_ok, "receipt": summarize(rr),
        "response_adapter_sha256": lj.get("adapter_sha256"), "category": lj.get("category"),
        "trace_root_ok": trace_root_ok(rr.get("payload") or {}),
    }

    lc_body = {"model": "Qwen/Qwen3.5-0.8B", "messages": [{"role": "user", "content": "Reply with one word: hi"}], "max_tokens": 8}
    st, h, raw = raw_request(RPC + "/holoio/local-chat/v1/chat/completions", "POST", json.dumps(lc_body).encode(),
                             {"Authorization": "Bearer " + KEY})
    rr = verify_receipt(h.get("x-holo-receipt"), raw, gw_pub, "holo-gw")
    lc_ok = bool(st == 200 and holo_gw_receipt_ok(rr) and rr.get("adapter") == "Qwen/Qwen3.5-0.8B")
    c["rpc_local_chat_holo_gw_ed25519_receipt"] = lc_ok
    ev["details"]["rpc_local_chat"] = {
        "status": st, "receipt_ok": lc_ok, "receipt": summarize(rr), "adapter": rr.get("adapter"),
        "trace_root_ok": trace_root_ok(rr.get("payload") or {}),
    }

    ab_body = {"model": "Qwen/Qwen3.5-0.8B-abliteration-v3", "messages": [{"role": "user", "content": "Reply with one word: hi"}], "max_tokens": 8}
    st, h, raw = raw_request(RPC + "/holoio/local-chat-abliterated/v1/chat/completions", "POST", json.dumps(ab_body).encode(),
                             {"Authorization": "Bearer " + KEY})
    rr = verify_receipt(h.get("x-holo-receipt"), raw, gw_pub, "holo-gw")
    ab_ok = bool(st == 200 and holo_gw_receipt_ok(rr) and rr.get("adapter") == "Qwen/Qwen3.5-0.8B-abliteration-v3")
    c["rpc_local_chat_abliterated_holo_gw_ed25519_receipt"] = ab_ok
    ev["details"]["rpc_local_chat_abliterated"] = {
        "status": st, "receipt_ok": ab_ok, "receipt": summarize(rr), "adapter": rr.get("adapter"),
        "trace_root_ok": trace_root_ok(rr.get("payload") or {}),
    }

    ev["all_checks_true"] = all(c.values())
    out = ROOT / "results" / "l10_stranger_receipts_conformance.json"
    out.write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all_checks_true": ev["all_checks_true"]}, indent=2))
    print(json.dumps({k: {kk: vv for kk, vv in v.items() if kk in ("status", "receipt_ok", "resolved", "adapter", "adapter_ok", "trace_root_ok", "response_adapter_sha256")} for k, v in ev["details"].items()}, indent=1))
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
