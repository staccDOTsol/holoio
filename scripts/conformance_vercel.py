#!/usr/bin/env python3
"""Vercel AI SDK data stream protocol conformance against https://rpc.holosol.xyz.

Checks:
  - /holoio/v1/stream UI Message Stream v1: x-vercel-ai-ui-message-stream: v1,
    SSE data parts in order (start, message-metadata, start-step, text-start,
    text-delta..., text-end, data-holoio-usage, finish-step, finish, [DONE]),
    assembled text, usage/data part, hr1 Ed25519 receipt over exact body bytes.
  - Legacy data stream protocol with x-vercel-ai-data-stream: v1:
    text/plain lines 0:"delta" + d:{"finishReason":"stop",...}, receipt.
  - Missing key JSON error 401.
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
URL = BASE + "/holoio/v1/stream"
MODEL = "holowire-qwen3.5-9b"
PUB = Ed25519PublicKey.from_public_bytes(bytes.fromhex(json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())["public_key_hex"]))


def post(body: dict, headers: dict | None = None):
    h = {"User-Agent": "holoio-vercel-conformance/1", "Content-Type": "application/json", "Accept": "text/event-stream, text/plain, application/json"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(URL, data=json.dumps(body).encode(), method="POST", headers=h)
    try:
        with urllib.request.urlopen(req, timeout=150) as r:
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
    ev = {"schema": "holoio/vercel-ai-stream-conformance/1", "generated_unix": int(time.time()), "endpoint": URL, "checks": {}, "details": {}}
    c = ev["checks"]
    auth = {"Authorization": "Bearer " + KEY}

    # UI message stream v1
    body = {"model": MODEL, "messages": [{"role": "user", "parts": [{"type": "text", "text": "Reply with one word: hello"}]}], "max_tokens": 16}
    st, h, rawb = post(body, auth)
    txt = rawb.decode("utf-8", "replace")
    parts = []
    done = False
    for block in txt.split("\n\n"):
        if block.startswith("data: "):
            payload = block[6:].strip()
            if payload == "[DONE]":
                done = True
            elif payload:
                try:
                    _ev = json.loads(payload)
                    if _ev.get("type") != "receipt":
                        parts.append(_ev)
                except Exception:
                    pass
    types = [p.get("type") for p in parts]
    text = "".join(p.get("delta", "") for p in parts if p.get("type") == "text-delta")
    usage_part = next((p.get("data") for p in parts if p.get("type") == "data-holoio-usage"), {})
    finish = next((p for p in parts if p.get("type") == "finish"), {})
    ev["details"]["ui_message_stream"] = {"status": st, "headers": {k: h.get(k) for k in ("content-type", "x-vercel-ai-ui-message-stream", "x-holo-adapter" if False else "x-holoio-adapter")},
                                          "types": types, "text": text[:80], "usage": usage_part, "finish": finish, "done_marker": done, "receipt": verify(h.get("x-holo-receipt"), rawb)}
    c["ui_stream_header_v1"] = st == 200 and (h.get("x-vercel-ai-ui-message-stream") == "v1") and "text/event-stream" in (h.get("content-type") or "")
    c["ui_stream_part_sequence"] = types[:4] == ["start", "message-metadata", "start-step", "text-start"] and "text-delta" in types and types[-4:] == ["text-end", "data-holoio-usage", "finish-step", "finish"] and done
    c["ui_stream_text_assembled"] = bool(text.strip()) and finish.get("finishReason") == "stop"
    c["ui_stream_usage_and_model"] = int(usage_part.get("promptTokens") or 0) > 0 and int(usage_part.get("completionTokens") or 0) > 0 and bool(usage_part.get("resolvedModel"))
    c["ui_stream_hr1_receipt"] = verify(h.get("x-holo-receipt"), rawb)

    # legacy data stream protocol
    st, h, rawb = post(body, dict(auth, **{"x-vercel-ai-data-stream": "v1"}))
    txt = rawb.decode("utf-8", "replace")
    lines = [ln for ln in txt.splitlines() if ln.strip()]
    text_deltas = []
    finish_obj = None
    for ln in lines:
        if ln.startswith("0:"):
            try:
                text_deltas.append(json.loads(ln[2:]))
            except Exception:
                pass
        elif ln.startswith("d:"):
            try:
                finish_obj = json.loads(ln[2:])
            except Exception:
                pass
    joined = "".join(text_deltas)
    ev["details"]["legacy_data_stream"] = {"status": st, "content_type": h.get("content-type"), "header": h.get("x-vercel-ai-data-stream"), "lines": len(lines), "text": joined[:80], "finish": finish_obj, "receipt": verify(h.get("x-holo-receipt"), rawb)}
    c["legacy_stream_header_v1"] = st == 200 and h.get("x-vercel-ai-data-stream") == "v1"
    c["legacy_stream_text_and_finish"] = bool(joined.strip()) and bool(finish_obj) and finish_obj.get("finishReason") == "stop" and int((finish_obj.get("usage") or {}).get("completionTokens") or 0) > 0
    c["legacy_stream_hr1_receipt"] = verify(h.get("x-holo-receipt"), rawb)

    # missing key error
    st, h, rawb = post(body)
    try:
        j = json.loads(rawb)
    except Exception:
        j = {}
    ev["details"]["missing_key"] = {"status": st, "error": j.get("error")}
    c["missing_key_401_json_error"] = st == 401 and (j.get("error") or {}).get("code") == "missing_api_key"

    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "vercel_ai_stream_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all": ev["all_checks_true"], "passed": sum(1 for v in c.values() if v), "total": len(c)}, indent=2))
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
