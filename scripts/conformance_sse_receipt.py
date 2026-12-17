#!/usr/bin/env python3
"""Uniform final in-stream receipt event conformance across every SSE stream."""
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
MODEL = "holowire-qwen3.5-9b"
PUB = Ed25519PublicKey.from_public_bytes(bytes.fromhex(json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())["public_key_hex"]))
MARK = b'data: {"type":"receipt","schema":"holoio/sse-receipt/1"'


def raw(path: str, body=None, headers=None, method: str = "POST"):
    h = {"User-Agent": "holoio-sse-receipt-conformance/1", "Accept": "text/event-stream, application/json"}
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


def _parse_hr1(hdr: str | None):
    if not hdr or not hdr.startswith("hr1."):
        return None
    try:
        _, kid, pb64, sb64 = hdr.split(".")
        pad = lambda x: x + "=" * (-len(x) % 4)  # noqa: E731
        PUB.verify(base64.urlsafe_b64decode(pad(sb64)), f"hr1.{kid}.{pb64}".encode())
        return json.loads(base64.urlsafe_b64decode(pad(pb64)))
    except Exception:
        return None


def verify_payload(rc, data: bytes) -> bool:
    return bool(rc) and rc.get("body") == hashlib.sha256(data).hexdigest() and rc.get("slot", 0) > 0


def check_stream(name: str, path: str, body, headers=None):
    st, h, rawb = raw(path, body, headers)
    idx = rawb.rfind(MARK)
    ok_status = st == 200 and "text/event-stream" in (h.get("content-type") or "") and idx > 0
    if idx < 0:
        return {"name": name, "status": st, "ct": h.get("content-type"), "error": rawb[:160].decode("utf-8", "replace")}, False
    prefix = rawb[:idx]
    ev_bytes = rawb[idx + len(b"data: "):].strip()
    try:
        ev = json.loads(ev_bytes.decode("utf-8"))
    except Exception:
        ev = {}
    # ensure this is the last event
    ev_ok = ev.get("type") == "receipt" and ev.get("schema") == "holoio/sse-receipt/1" and rawb[idx:].count(b"data: ") == 1
    trans_ok = ev.get("transcript_sha256") == hashlib.sha256(prefix).hexdigest()
    stream_rec_ok = verify_payload(_parse_hr1(ev.get("receipt")), prefix)
    header_rc = _parse_hr1(h.get("x-holo-receipt"))
    header_ok = verify_payload(header_rc, rawb)
    det = {"name": name, "status": st, "path": path, "ct": h.get("content-type"), "prefix_bytes": len(prefix), "receipt_event": ev,
           "event_ok": ev_ok, "transcript_ok": trans_ok, "stream_receipt_ok": stream_rec_ok, "header_receipt_ok": header_ok}
    return det, bool(ok_status and ev_ok and trans_ok and stream_rec_ok and header_ok)


def check_ndjson(name: str, path: str, body, headers=None):
    st, h, rawb = raw(path, body, headers or {"Authorization": "Bearer " + KEY})
    lines = rawb.splitlines(keepends=True)
    ok = False; det = {"name": name, "status": st, "lines": len(lines), "ct": h.get("content-type")}
    if st == 200 and "application/x-ndjson" in (h.get("content-type") or "") and len(lines) >= 2:
        try:
            ev = json.loads(lines[-1].decode("utf-8"))
        except Exception:
            ev = {}
        prefix = b"".join(lines[:-1])
        rec_ok = verify_payload(_parse_hr1(ev.get("receipt")), prefix)
        trans_ok = ev.get("transcript_sha256") == hashlib.sha256(prefix).hexdigest()
        head_ok = verify_payload(_parse_hr1(h.get("x-holo-receipt")), rawb)
        ok = ev.get("type") == "receipt" and ev.get("schema") == "holoio/sse-receipt/1" and bool(ev.get("ndjson")) and rec_ok and trans_ok and head_ok and len(prefix) > 0
        det.update({"receipt_event": {k: ev.get(k) for k in ("type", "schema", "ndjson", "transcript_sha256", "slot")}, "stream_receipt_ok": rec_ok, "transcript_ok": trans_ok, "header_receipt_ok": head_ok})
    return det, ok


def check_passthrough_stream(name: str, url: str, max_seconds: float = 6.0):
    det = {"name": name, "url": url, "receipts": []}
    ok = False
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "holoio-sse-receipt-conformance/1", "Accept": "text/event-stream"})
        with urllib.request.urlopen(req, timeout=10) as r:
            upstream = bytearray()
            pending = bytearray()
            deadline = time.time() + max_seconds
            n_ok = 0
            while time.time() < deadline and n_ok < 2:
                line = r.readline()
                if not line:
                    break
                pending.extend(line)
                if line in (b"\n", b"\r\n"):
                    block = bytes(pending); pending.clear()
                    if block.startswith(b'data: {"type":"receipt"'):
                        try:
                            ev = json.loads(block[len(b"data: "):].strip().decode("utf-8"))
                        except Exception:
                            ev = {}
                        up = bytes(upstream)
                        r_ok = verify_payload(_parse_hr1(ev.get("receipt")), up)
                        t_ok = ev.get("transcript_sha256") == hashlib.sha256(up).hexdigest()
                        b_ok = int(ev.get("upstream_bytes") or -1) == len(up)
                        det["receipts"].append({"seq": ev.get("seq"), "upstream_bytes": len(up), "receipt_ok": r_ok, "transcript_ok": t_ok, "bytes_ok": b_ok, "stream": ev.get("stream")})
                        if r_ok and t_ok and b_ok and ev.get("stream") is True:
                            n_ok += 1
                    else:
                        upstream.extend(block)
            ok = n_ok >= 1 and len(upstream) > 0
            det["verified_receipts"] = n_ok
            det["upstream_event_bytes"] = len(upstream)
    except Exception as e:
        det["error"] = type(e).__name__ + ": " + str(e)[:200]
    return det, bool(ok)


def main() -> int:
    ev = {"schema": "holoio/sse-receipt-conformance/1", "generated_unix": int(time.time()), "checks": {}, "details": {}}
    c = ev["checks"]
    auth = {"Authorization": "Bearer " + KEY}
    cases = [
        ("openai_chat_sse", "/v1/chat/completions", {"model": MODEL, "messages": [{"role": "user", "content": "Reply with one word: hello"}], "max_tokens": 8, "stream": True}, None),
        ("openai_completions_sse", "/v1/completions", {"model": MODEL, "prompt": "Reply with one word", "max_tokens": 8, "stream": True}, None),
        ("anthropic_messages_sse", "/v1/messages", {"model": MODEL, "max_tokens": 8, "stream": True, "messages": [{"role": "user", "content": "Reply with one word: hello"}]}, {"x-api-key": KEY, "anthropic-version": "2023-06-01"}),
        ("openai_responses_sse", "/v1/responses", {"model": MODEL, "input": "Reply with one word: hello", "max_output_tokens": 8, "stream": True}, None),
        ("gemini_stream_sse", "/v1beta/models/" + MODEL + ":streamGenerateContent?alt=sse&key=" + KEY, {"contents": [{"role": "user", "parts": [{"text": "Reply with one word: hello"}]}], "generationConfig": {"maxOutputTokens": 8}}, {}),
        ("llamacpp_completion_sse", "/completion", {"model": MODEL, "prompt": "Reply with one word", "n_predict": 8, "stream": True}, None),
        ("hf_inference_sse", "/models/" + MODEL, {"inputs": "Reply with one word: hello", "parameters": {"max_new_tokens": 8}}, {"Accept": "text/event-stream"}),
        ("cohere_chat_sse", "/v2/chat", {"model": MODEL, "messages": [{"role": "user", "content": "Reply with one word: hello"}], "max_tokens": 8, "stream": True}, None),
        ("ag_ui_sse", "/holoio/ag-ui", {"threadId": "t-sse", "runId": "r-sse", "messages": [{"id": "m1", "role": "user", "content": "Reply with one word: hello"}], "forwardedProps": {"model": MODEL, "maxTokens": 8}}, None),
        ("a2a_message_stream_sse", "/holoio/a2a", {"jsonrpc": "2.0", "id": "sse-1", "method": "message/stream", "params": {"message": {"role": "user", "parts": [{"kind": "text", "text": "Reply with one word: hello"}], "messageId": "m1", "contextId": "ctx-sse"}, "metadata": {"model": MODEL, "maxTokens": 8}}}, None),
        ("vercel_ui_stream_sse", "/holoio/v1/stream", {"model": MODEL, "messages": [{"role": "user", "parts": [{"type": "text", "text": "Reply with one word: hello"}]}], "max_tokens": 8}, None),
    ]
    for name, path, body, extra_h in cases:
        det, ok = check_stream(name, path, body, dict(auth, **extra_h) if extra_h is not None else auth)
        ev["details"][name] = det
        c["sse_receipt_" + name] = ok
    # OpenAI tool stream and structured stream also get the uniform event
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}
    det, ok = check_stream("openai_structured_sse", "/v1/chat/completions", {"model": MODEL, "messages": [{"role": "user", "content": "Return JSON with ok true"}], "max_tokens": 80, "stream": True, "response_format": {"type": "json_schema", "json_schema": {"name": "ok_only", "schema": schema, "strict": True}}}, auth)
    ev["details"]["openai_structured_sse"] = det
    c["sse_receipt_openai_structured_sse"] = ok
    # NDJSON streams (Ollama shapes) carry uniform final receipt line
    for name, path, body in [
        ("ollama_chat_ndjson", "/api/chat", {"model": MODEL, "messages": [{"role": "user", "content": "Reply with one word: hello"}], "stream": True, "options": {"num_predict": 8}}),
        ("ollama_generate_ndjson", "/api/generate", {"model": MODEL, "prompt": "Reply with one word: hello", "stream": True, "options": {"num_predict": 8}}),
    ]:
        det, ok = check_ndjson(name, path, body)
        ev["details"][name] = det
        c["ndjson_receipt_" + name] = ok
    # Pass-through unbounded SSE stream via signing proxy (bench events)
    det, ok = check_passthrough_stream("bench_events_passthrough_sse", BASE + "/holoio/v1/bench/events")
    ev["details"]["bench_events_passthrough_sse"] = det
    c["passthrough_sse_receipt_bench_events"] = ok
    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "sse_receipt_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all": ev["all_checks_true"], "passed": sum(1 for v in c.values() if v), "total": len(c)}, indent=2))
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
