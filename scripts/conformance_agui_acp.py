#!/usr/bin/env python3
"""AG-UI and Agent Client Protocol (ACP) conformance against https://rpc.holosol.xyz."""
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


def raw(method: str, path: str, body=None, headers=None):
    h = {"User-Agent": "holoio-agui-acp-conformance/1", "Accept": "application/json, text/event-stream, application/x-ndjson"}
    if body is not None:
        h["Content-Type"] = "application/json"
    if headers:
        h.update(headers)
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode() if body is not None else None, method=method, headers=h)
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
    ev = {"schema": "holoio/agui-acp-conformance/1", "generated_unix": int(time.time()), "checks": {}, "details": {}}
    c = ev["checks"]
    auth = {"Authorization": "Bearer " + KEY}

    # ---------------- AG-UI ----------------
    st, h, rawb = raw("POST", "/holoio/ag-ui", {"threadId": "th-1", "runId": "run-1", "state": {}, "messages": [{"id": "m1", "role": "user", "content": "Reply with one word: hello"}],
                                                 "tools": [], "context": [], "forwardedProps": {"model": MODEL, "maxTokens": 16}}, auth)
    txt = rawb.decode("utf-8", "replace")
    events = []
    for ln in txt.splitlines():
        if ln.startswith("data: "):
            try:
                _ev = json.loads(ln[6:])
                if _ev.get("type") == "receipt":
                    continue
                events.append(_ev)
            except Exception:
                pass
    types = [e.get("type") for e in events]
    content = "".join(e.get("delta", "") for e in events if e.get("type") == "TEXT_MESSAGE_CONTENT")
    ev["details"]["ag_ui"] = {"status": st, "ct": h.get("content-type"), "types": types, "text": content[:80], "receipt": verify(h.get("x-holo-receipt"), rawb)}
    c["ag_ui_sse_events"] = st == 200 and "text/event-stream" in (h.get("content-type") or "") and types[:2] == ["RUN_STARTED", "TEXT_MESSAGE_START"] and "TEXT_MESSAGE_CONTENT" in types and types[-2:] == ["TEXT_MESSAGE_END", "RUN_FINISHED"] and bool(content.strip())
    c["ag_ui_run_ids_echo"] = bool(events) and events[0].get("threadId") == "th-1" and events[0].get("runId") == "run-1" and events[-1].get("threadId") == "th-1"
    c["ag_ui_receipt"] = verify(h.get("x-holo-receipt"), rawb)
    st, h, rawb = raw("POST", "/holoio/ag-ui", {"threadId": "th-1", "runId": "run-2", "messages": [{"id": "m1", "role": "user", "content": "hi"}]})
    c["ag_ui_missing_key_401"] = st == 401

    # ---------------- ACP ----------------
    st, h, rawb = raw("POST", "/holoio/acp", {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1, "clientCapabilities": {}, "clientInfo": {"name": "conformance", "version": "1"}}})
    j = json.loads(rawb)
    res = j.get("result") or {}
    ev["details"]["acp_initialize"] = {"status": st, "result": res}
    c["acp_initialize"] = st == 200 and res.get("protocolVersion") == 1 and (res.get("agentInfo") or {}).get("name") == "HoloIO ACP" and isinstance(res.get("agentCapabilities"), dict)

    st, h, rawb = raw("POST", "/holoio/acp", {"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"cwd": "/tmp", "mcpServers": []}})
    j = json.loads(rawb)
    sid = (j.get("result") or {}).get("sessionId")
    ev["details"]["acp_session_new"] = {"status": st, "sessionId": sid}
    c["acp_session_new"] = st == 200 and str(sid or "").startswith("sess_")

    st, h, rawb = raw("POST", "/holoio/acp", {"jsonrpc": "2.0", "id": 3, "method": "session/prompt", "params": {"sessionId": sid, "prompt": [{"type": "text", "text": "Reply with one word: hello"}]}}, auth)
    lines = [json.loads(x) for x in rawb.decode("utf-8", "replace").splitlines() if x.strip()] if st == 200 else []
    notes = [x for x in lines if x.get("method") == "session/update"]
    final = next((x for x in lines if "result" in x or "error" in x), {})
    chunks = [((n.get("params") or {}).get("update") or {}) for n in notes]
    text = "".join(((u.get("content") or {}).get("text") or "") for u in chunks if u.get("sessionUpdate") == "agent_message_chunk")
    ev["details"]["acp_prompt"] = {"status": st, "ct": h.get("content-type"), "notifications": len(notes), "text": text[:80], "final": final, "receipt": verify(h.get("x-holo-receipt"), rawb)}
    c["acp_session_prompt_stream"] = st == 200 and "application/x-ndjson" in (h.get("content-type") or "") and len(notes) >= 1 and bool(text.strip()) and "result" in final and (final.get("result") or {}).get("stopReason") == "end_turn"
    c["acp_prompt_receipt"] = verify(h.get("x-holo-receipt"), rawb)

    st, h, rawb = raw("POST", "/holoio/acp", {"jsonrpc": "2.0", "id": 4, "method": "session/prompt", "params": {"sessionId": sid, "prompt": [{"type": "text", "text": "hi"}]}})
    j = json.loads(rawb)
    ev["details"]["acp_missing_key"] = {"status": st, "error": j.get("error")}
    c["acp_prompt_missing_key_error"] = st == 200 and (j.get("error") or {}).get("code") == -32001
    st, h, rawb = raw("POST", "/holoio/acp", {"jsonrpc": "2.0", "id": 5, "method": "no/such", "params": {}})
    j = json.loads(rawb)
    c["acp_unknown_method_32601"] = st == 200 and (j.get("error") or {}).get("code") == -32601
    st, h, rawb = raw("POST", "/holoio/acp", {"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": sid}})
    c["acp_notification_202"] = st == 202 and rawb == b""
    st, h, rawb = raw("POST", "/holoio/acp", {"jsonrpc": "2.0", "id": 6, "method": "session/close", "params": {"sessionId": sid}})
    c["acp_session_close"] = st == 200 and "result" in json.loads(rawb)

    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "agui_acp_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all": ev["all_checks_true"], "passed": sum(1 for v in c.values() if v), "total": len(c)}, indent=2))
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
