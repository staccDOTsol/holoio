#!/usr/bin/env python3
"""HoloIO WebSocket transport conformance (live wss://rpc.holosol.xyz/holoio/ws).

Checks RFC6455 upgrade, start/delta/done frame sequence, canonical transcript,
Ed25519 hr1 receipt over the exact transcript bytes, ping/pong, connection
reuse, missing-key error frame, invalid-JSON error frame, and HTTP 426 without
upgrade. Official websocket-client 1.9.2 is the client.
"""
from __future__ import annotations

import base64
import hashlib
import json
import pathlib
import time
import urllib.error
import urllib.request

import websocket
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

ROOT = pathlib.Path(__file__).resolve().parents[1]
KEY = pathlib.Path("/tmp/recovered_key.txt").read_text().strip()
WS = "wss://rpc.holosol.xyz/holoio/ws"
MODEL = "holowire-qwen3.5-9b"
PUB = Ed25519PublicKey.from_public_bytes(bytes.fromhex(json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())["public_key_hex"]))


def canon(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def verify_receipt(hdr: str | None, transcript: bytes) -> dict:
    if not hdr or not hdr.startswith("hr1."):
        return {"ok": False, "error": "missing"}
    try:
        _, kid, pb64, sb64 = hdr.split(".")
        pad = lambda x: x + "=" * (-len(x) % 4)  # noqa: E731
        PUB.verify(base64.urlsafe_b64decode(pad(sb64)), f"hr1.{kid}.{pb64}".encode())
        rc = json.loads(base64.urlsafe_b64decode(pad(pb64)))
        body_hex = hashlib.sha256(transcript).hexdigest()
        return {"ok": rc.get("body") == body_hex and rc.get("slot", 0) > 0 and rc.get("sig_alg") == "ed25519",
                "body_ok": rc.get("body") == body_hex, "slot": rc.get("slot"), "kid": kid, "kind": rc.get("kind")}
    except Exception as e:
        return {"ok": False, "error": str(e)[:120]}


def ws_chat(ws, text: str, max_tokens: int = 16):
    ws.send(json.dumps({"model": MODEL, "messages": [{"role": "user", "content": text}], "max_tokens": max_tokens}))
    frames = []
    done = None
    deadline = time.time() + 120
    while time.time() < deadline:
        ws.settimeout(max(1.0, deadline - time.time()))
        raw = ws.recv()
        obj = json.loads(raw)
        if obj.get("type") == "error":
            return [obj], obj
        if obj.get("type") == "done":
            done = obj
            break
        frames.append(obj)
    return frames, done


def main() -> int:
    ev = {"schema": "holoio/websocket-conformance/1", "generated_unix": int(time.time()), "endpoint": WS, "checks": {}, "details": {}}
    c = ev["checks"]

    # HTTP 426 without upgrade
    req = urllib.request.Request("https://rpc.holosol.xyz/holoio/ws", method="GET", headers={"User-Agent": "holoio-ws-conformance/1"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            st426, body426 = r.status, r.read()
    except urllib.error.HTTPError as e:
        st426, body426 = e.code, e.read()
    ev["details"]["no_upgrade"] = {"status": st426, "body": body426[:160].decode("utf-8", "replace")}
    c["http_426_without_upgrade"] = st426 == 426

    ws = websocket.create_connection(WS, header=["Authorization: Bearer " + KEY, "User-Agent: holoio-ws-conformance/1"], timeout=30)
    try:
        # ping/pong
        ws.send(json.dumps({"type": "ping"}))
        pong = json.loads(ws.recv())
        ev["details"]["pong"] = pong
        c["ping_pong"] = pong.get("type") == "pong" and int(pong.get("ts") or 0) > 0

        # chat 1
        frames, done = ws_chat(ws, "Reply with one word: hello")
        events = [f for f in frames if f.get("type") in ("start", "delta")]
        seqs = [f.get("sequence_number") for f in events]
        content = "".join(f.get("delta", "") for f in events if f.get("type") == "delta")
        transcript = canon(events)
        rec = verify_receipt((done or {}).get("receipt"), transcript)
        ev["details"]["chat1"] = {"frames": len(events), "content": content[:80], "seqs": seqs, "done": {k: (v if k != "receipt" else (v or "")[:40] + "...") for k, v in (done or {}).items()}, "receipt": rec,
                                  "transcript_sha_match": (done or {}).get("transcript_sha256") == hashlib.sha256(transcript).hexdigest()}
        c["ws_start_delta_done_sequence"] = bool(events) and events[0].get("type") == "start" and seqs == list(range(len(seqs))) and any(f.get("type") == "delta" for f in events) and bool((done or {}).get("id")) and (done or {}).get("finish_reason") == "stop"
        c["ws_content_assembled"] = bool(content.strip()) and (done or {}).get("content_sha256") == hashlib.sha256(content.encode()).hexdigest()
        c["ws_transcript_sha256"] = bool(done) and done.get("transcript_sha256") == hashlib.sha256(transcript).hexdigest()
        c["ws_hr1_receipt_verified"] = rec.get("ok") is True
        c["ws_usage_reported"] = int(((done or {}).get("usage") or {}).get("total_tokens") or 0) > 0

        # chat 2 on same connection
        frames2, done2 = ws_chat(ws, "Reply with one word: world")
        events2 = [f for f in frames2 if f.get("type") in ("start", "delta")]
        content2 = "".join(f.get("delta", "") for f in events2 if f.get("type") == "delta")
        rec2 = verify_receipt((done2 or {}).get("receipt"), canon(events2))
        ev["details"]["chat2"] = {"content": content2[:80], "receipt": rec2, "id_differs": (done2 or {}).get("id") != (done or {}).get("id")}
        c["ws_connection_reuse"] = bool(content2.strip()) and rec2.get("ok") is True and (done2 or {}).get("id") != (done or {}).get("id")

        # invalid json frame -> error frame, connection stays usable
        ws.send("{not json")
        errj = json.loads(ws.recv())
        ev["details"]["invalid_json_error"] = errj
        c["ws_invalid_json_error_frame"] = errj.get("type") == "error" and (errj.get("error") or {}).get("code") == "invalid_json"
    finally:
        try:
            ws.close()
        except Exception:
            pass

    # missing key -> error frame; session field fallback works
    ws2 = websocket.create_connection(WS, header=["User-Agent: holoio-ws-conformance/1"], timeout=30)
    try:
        ws2.send(json.dumps({"model": MODEL, "messages": [{"role": "user", "content": "hi"}], "max_tokens": 8}))
        err = json.loads(ws2.recv())
        ev["details"]["missing_key_error"] = err
        c["ws_missing_key_error_frame"] = err.get("type") == "error" and (err.get("error") or {}).get("code") == "missing_api_key"
        ws2.send(json.dumps({"model": MODEL, "messages": [{"role": "user", "content": "Reply with one word: hello"}], "max_tokens": 16, "session": KEY}))
        frames3, done3 = ws_chat(ws2, "Reply with one word: hello") if False else ([], None)
        # manual read since we already sent
        frames3 = []
        done3 = None
        deadline = time.time() + 120
        while time.time() < deadline:
            ws2.settimeout(max(1.0, deadline - time.time()))
            obj = json.loads(ws2.recv())
            if obj.get("type") == "done":
                done3 = obj
                break
            if obj.get("type") == "error":
                break
            frames3.append(obj)
        rec3 = verify_receipt((done3 or {}).get("receipt"), canon(frames3))
        ev["details"]["session_field"] = {"frames": len(frames3), "receipt": rec3, "done_id": (done3 or {}).get("id")}
        c["ws_session_field_fallback"] = bool(done3) and rec3.get("ok") is True
    finally:
        try:
            ws2.close()
        except Exception:
            pass

    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "websocket_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all": ev["all_checks_true"], "passed": sum(1 for v in c.values() if v), "total": len(c)}, indent=2))
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
