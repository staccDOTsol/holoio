#!/usr/bin/env python3
"""OpenAI Responses adapter conformance vs live https://rpc.holosol.xyz.

Checks raw JSON, typed SSE event sequence, retrieval, Ed25519 hr1 receipt over
exact response bytes, and the official openai SDK responses.create / stream /
tools+reasoning / background paths.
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
BASE = "https://rpc.holosol.xyz"
PUB = Ed25519PublicKey.from_public_bytes(bytes.fromhex(json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())["public_key_hex"]))


def raw(method: str, path: str, body=None, headers=None, session: bool = True):
    h = {"User-Agent": "holoio-responses-conformance/1", "Accept": "application/json"}
    if session:
        h["Authorization"] = "Bearer " + KEY
    if body is not None:
        h["Content-Type"] = "application/json"
    if headers:
        h.update(headers)
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode() if body is not None else None, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()


def verify(hdr: str, rawb: bytes) -> dict:
    if not hdr or not hdr.startswith("hr1."):
        return {"ok": False}
    _, kid, pb64, sb64 = hdr.split(".")
    pad = lambda s: s + "=" * (-len(s) % 4)  # noqa: E731
    try:
        PUB.verify(base64.urlsafe_b64decode(pad(sb64)), f"hr1.{kid}.{pb64}".encode())
        sig = True
    except Exception:
        sig = False
    rc = {}
    try:
        rc = json.loads(base64.urlsafe_b64decode(pad(pb64)))
    except Exception:
        pass
    return {"ok": sig and rc.get("body") == hashlib.sha256(rawb).hexdigest() and rc.get("slot", 0) > 0, "sig": sig, "slot": rc.get("slot")}


def main() -> int:
    ev = {"schema": "holoio/responses-adapter-conformance/1", "generated_unix": int(time.time()), "checks": {}}
    body = {
        "model": "holowire-qwen3.5-9b", "instructions": "Reply with one word.",
        "input": [{"role": "user", "content": [{"type": "input_text", "text": "Reply with one word: hello"}]}],
        "max_output_tokens": 16, "reasoning": {"effort": "low"},
        "tools": [{"type": "function", "name": "get_weather", "description": "Get weather", "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}],
        "background": False,
    }
    st, h, rawb = raw("POST", "/v1/responses", body)
    j = json.loads(rawb)
    rec = verify(h.get("x-holo-receipt"), rawb)
    text = "".join(p.get("text", "") for it in j.get("output", []) if it.get("type") == "message" for p in it.get("content", []) if p.get("type") == "output_text") if isinstance(j, dict) else ""
    ev["raw_responses"] = {"status": st, "object": j.get("object"), "id": j.get("id"), "status_field": j.get("status"), "text": text,
                           "output_types": [i.get("type") for i in j.get("output", [])] if isinstance(j, dict) else None,
                           "usage": j.get("usage"), "receipt": rec, "error": j.get("error") if isinstance(j, dict) else None}
    ev["checks"]["raw_responses_200"] = st == 200 and j.get("object") == "response" and j.get("status") == "completed" and bool(text)
    ev["checks"]["raw_responses_receipt"] = rec["ok"]
    ev["checks"]["raw_responses_input_items_tools_reasoning"] = st == 200 and isinstance(j.get("tools"), list) and len(j["tools"]) == 1 and (j.get("reasoning") or {}).get("effort") == "low" and j.get("instructions") == "Reply with one word."
    rid = j.get("id")
    st2, h2, rawb2 = raw("GET", "/v1/responses/" + str(rid), session=False)
    j2 = json.loads(rawb2) if st2 == 200 else {}
    ev["raw_responses_retrieve"] = {"status": st2, "id": j2.get("id")}
    ev["checks"]["raw_responses_retrieve_ok"] = st2 == 200 and j2.get("id") == rid

    st, h, rawb = raw("POST", "/v1/responses", dict(body, stream=True))
    txt = rawb.decode("utf-8", "replace")
    recs = verify(h.get("x-holo-receipt"), rawb)
    events = [ln.split("event: ", 1)[1].strip() for ln in txt.splitlines() if ln.startswith("event: ")]
    datas = []
    for ln in txt.splitlines():
        if ln.startswith("data: "):
            try:
                _d = json.loads(ln[6:])
                if _d.get("type") != "receipt":
                    datas.append(_d)
            except Exception:
                pass
    seq = [d.get("sequence_number") for d in datas]
    need = ["response.created", "response.in_progress", "response.output_item.added", "response.content_part.added", "response.output_text.delta",
            "response.output_text.done", "response.content_part.done", "response.output_item.done", "response.completed"]
    ev["raw_responses_stream"] = {"status": st, "ct": h.get("content-type"), "events": events, "seq": seq, "receipt": recs,
                                  "done_text": "".join(d.get("delta", "") for d in datas if d.get("type") == "response.output_text.delta")}
    ev["checks"]["raw_responses_stream_typed_events"] = st == 200 and "text/event-stream" in (h.get("content-type") or "") and all(e in events for e in need)
    ev["checks"]["raw_responses_stream_sequence"] = seq == list(range(len(seq))) and len(seq) == len(events)
    ev["checks"]["raw_responses_stream_receipt"] = recs["ok"]

    try:
        import openai
        client = openai.OpenAI(api_key=KEY, base_url=BASE + "/v1", timeout=120)
        r = client.responses.create(model="holowire-qwen3.5-9b", input="Reply with one word: hello", max_output_tokens=16)
        out_text = getattr(r, "output_text", "")
        ev["sdk_responses"] = {"id": r.id, "status": r.status, "model": r.model, "output_text": out_text[:80], "output_types": [o.type for o in r.output]}
        ev["checks"]["sdk_responses_create_ok"] = r.status == "completed" and bool(out_text)
        deltas = []
        with client.responses.stream(model="holowire-qwen3.5-9b", input="Reply with one word: hello", max_output_tokens=16) as stream:
            for e in stream:
                if e.type == "response.output_text.delta":
                    deltas.append(e.delta)
            final = stream.get_final_response()
        ev["sdk_responses_stream"] = {"deltas": "".join(deltas)[:80], "final_status": getattr(final, "status", None), "final_text": getattr(final, "output_text", "")[:80]}
        ev["checks"]["sdk_responses_stream_ok"] = bool("".join(deltas)) and getattr(final, "status", None) == "completed"
        r2 = client.responses.create(model="holowire-qwen3.5-9b", instructions="Reply with one word.", input=[{"role": "user", "content": "Reply with one word: hello"}],
                                     max_output_tokens=16, reasoning={"effort": "low"},
                                     tools=[{"type": "function", "name": "get_weather", "description": "Get weather", "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}])
        ev["sdk_responses_tools"] = {"status": r2.status, "tools": len(r2.tools or []), "text": getattr(r2, "output_text", "")[:60]}
        ev["checks"]["sdk_responses_tools_reasoning_ok"] = r2.status == "completed" and len(r2.tools or []) == 1 and bool(getattr(r2, "output_text", ""))
        r3 = client.responses.create(model="holowire-qwen3.5-9b", input="Reply with one word: hello", max_output_tokens=16, background=True)
        ev["sdk_responses_background"] = {"id": r3.id, "background": getattr(r3, "background", None), "status": r3.status}
        ev["checks"]["sdk_responses_background_ok"] = bool(r3.id) and r3.status in ("completed", "in_progress", "queued")
    except Exception as e:
        ev["sdk_responses"] = {"error": type(e).__name__ + ": " + str(e)[:400]}
        for k in ("sdk_responses_create_ok", "sdk_responses_stream_ok", "sdk_responses_tools_reasoning_ok", "sdk_responses_background_ok"):
            ev["checks"].setdefault(k, False)
    ev["all_checks_true"] = all(ev["checks"].values())
    (ROOT / "results" / "responses_adapter_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": ev["checks"], "all": ev["all_checks_true"]}, indent=2))
    print(json.dumps({k: ev.get(k) for k in ("raw_responses", "raw_responses_stream", "sdk_responses", "sdk_responses_tools", "sdk_responses_background")}, indent=1)[:1800])
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
