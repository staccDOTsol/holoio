#!/usr/bin/env python3
"""HoloIO A2A (Agent2Agent) adapter conformance against https://rpc.holosol.xyz.

Checks agent card discovery, message/send task artifact, tasks/get, tasks/cancel
terminal error, message/stream SSE status-update/artifact-update/status-update
events, unknown method error, missing key 401, and hr1 Ed25519 receipts.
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
A2A = BASE + "/holoio/a2a"
MODEL = "holowire-qwen3.5-9b"
PUB = Ed25519PublicKey.from_public_bytes(bytes.fromhex(json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())["public_key_hex"]))


def raw(method: str, url: str, body=None, headers=None):
    h = {"User-Agent": "holoio-a2a-conformance/1", "Accept": "application/json, text/event-stream"}
    if body is not None:
        h["Content-Type"] = "application/json"
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None, method=method, headers=h)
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
    ev = {"schema": "holoio/a2a-conformance/1", "generated_unix": int(time.time()), "endpoint": A2A, "checks": {}, "details": {}}
    c = ev["checks"]
    auth = {"Authorization": "Bearer " + KEY}

    # agent card
    st, h, rawb = raw("GET", BASE + "/holoio/.well-known/agent-card.json")
    card = json.loads(rawb) if st == 200 else {}
    ev["details"]["agent_card"] = {"status": st, "name": card.get("name"), "url": card.get("url"), "protocolVersion": card.get("protocolVersion"), "skills": [s.get("id") for s in (card.get("skills") or [])], "receipt": verify(h.get("x-holo-receipt"), rawb)}
    c["a2a_agent_card"] = st == 200 and bool(card.get("name")) and card.get("url", "").endswith("/holoio/a2a") and bool(card.get("skills")) and bool(card.get("supportedInterfaces")) and (card.get("capabilities") or {}).get("streaming") is True
    c["a2a_agent_card_receipt"] = verify(h.get("x-holo-receipt"), rawb)

    msg = {"role": "user", "parts": [{"kind": "text", "text": "Reply with one word: hello"}], "messageId": "u-1", "contextId": "ctx-conf-1"}
    st, h, rawb = raw("POST", A2A, {"jsonrpc": "2.0", "id": "a2a-1", "method": "message/send", "params": {"message": msg, "metadata": {"model": MODEL, "maxTokens": 16}}}, auth)
    j = json.loads(rawb)
    task = j.get("result") or {}
    parts = ((task.get("artifacts") or [{}])[0].get("parts")) or []
    text = "".join(p.get("text", "") for p in parts if isinstance(p, dict) and p.get("kind") == "text")
    data_part = next((p.get("data") for p in parts if isinstance(p, dict) and p.get("kind") == "data"), {})
    tid = task.get("id")
    ev["details"]["message_send"] = {"status": st, "task_id": tid, "state": (task.get("status") or {}).get("state"), "text": text[:80], "data": data_part, "kind": task.get("kind"), "history": len(task.get("history") or []), "receipt": verify(h.get("x-holo-receipt"), rawb)}
    c["a2a_message_send_task"] = st == 200 and task.get("kind") == "task" and (task.get("status") or {}).get("state") == "completed" and bool(tid) and bool(text.strip()) and len(task.get("history") or []) == 2
    c["a2a_artifact_metadata"] = bool(data_part.get("contentSha256")) and bool(data_part.get("model")) and int(data_part.get("creditsCharged") or 0) > 0
    c["a2a_message_send_receipt"] = verify(h.get("x-holo-receipt"), rawb)

    st, h, rawb = raw("POST", A2A, {"jsonrpc": "2.0", "id": "a2a-2", "method": "tasks/get", "params": {"id": tid}})
    j = json.loads(rawb)
    c["a2a_tasks_get"] = st == 200 and (j.get("result") or {}).get("id") == tid and (j.get("result") or {}).get("status", {}).get("state") == "completed"
    st, h, rawb = raw("POST", A2A, {"jsonrpc": "2.0", "id": "a2a-3", "method": "tasks/get", "params": {"id": "task_missing"}})
    j = json.loads(rawb)
    c["a2a_tasks_get_unknown_error"] = st == 200 and (j.get("error") or {}).get("code") == -32001

    st, h, rawb = raw("POST", A2A, {"jsonrpc": "2.0", "id": "a2a-4", "method": "tasks/cancel", "params": {"id": tid}})
    j = json.loads(rawb)
    ev["details"]["cancel_terminal"] = {"status": st, "error": j.get("error")}
    c["a2a_tasks_cancel_terminal_error"] = st == 200 and (j.get("error") or {}).get("code") == -32002

    # streaming
    st, h, rawb = raw("POST", A2A, {"jsonrpc": "2.0", "id": "a2a-5", "method": "message/stream", "params": {"message": msg, "metadata": {"model": MODEL, "maxTokens": 16}}}, dict(auth, Accept="text/event-stream"))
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
    kinds = [(e.get("result") or {}).get("kind") for e in events]
    states = [((e.get("result") or {}).get("status") or {}).get("state") for e in events if (e.get("result") or {}).get("kind") == "status-update"]
    art_txt = ""
    for e in events:
        r = e.get("result") or {}
        if r.get("kind") == "artifact-update":
            art_txt = "".join(p.get("text", "") for p in ((r.get("artifact") or {}).get("parts") or []) if isinstance(p, dict))
    ev["details"]["message_stream"] = {"status": st, "ct": h.get("content-type"), "kinds": kinds, "states": states, "text": art_txt[:80], "final_flags": [(e.get("result") or {}).get("final") for e in events], "receipt": verify(h.get("x-holo-receipt"), rawb)}
    c["a2a_message_stream_events"] = st == 200 and "text/event-stream" in (h.get("content-type") or "") and kinds == ["status-update", "artifact-update", "status-update"] and states == ["working", "completed"] and bool(art_txt.strip()) and (events[-1].get("result") or {}).get("final") is True
    c["a2a_message_stream_receipt"] = verify(h.get("x-holo-receipt"), rawb)

    # errors
    st, h, rawb = raw("POST", A2A, {"jsonrpc": "2.0", "id": "a2a-6", "method": "no/such_method", "params": {}})
    j = json.loads(rawb)
    c["a2a_unknown_method_32601"] = st == 200 and (j.get("error") or {}).get("code") == -32601
    st, h, rawb = raw("POST", A2A, {"jsonrpc": "2.0", "id": "a2a-7", "method": "message/send", "params": {"message": msg}})
    j = json.loads(rawb)
    ev["details"]["missing_key"] = {"status": st, "error": j.get("error")}
    c["a2a_missing_key_401"] = st == 401 and (j.get("error") or {}).get("code") == -32001

    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "a2a_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all": ev["all_checks_true"], "passed": sum(1 for v in c.values() if v), "total": len(c)}, indent=2))
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
