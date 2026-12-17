#!/usr/bin/env python3
"""OpenAI Realtime conformance: WebSocket /v1/realtime + WebRTC /v1/realtime/calls.

Covers session.created/update, PCM16 audio-buffer append/commit, faster-whisper
transcription events, response.create -> text + audio PCM deltas, response.done
with hr1 Ed25519 receipt, error handling, and missing-auth 401 on both transports.
Uses free local Qwen/Qwen3.5-0.8B chat for response generation (no paid model call).
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import pathlib
import subprocess
import time
import urllib.error
import urllib.request

import websocket
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

ROOT = pathlib.Path(__file__).resolve().parents[1]
BASE = "https://rpc.holosol.xyz"
WS_URL = "wss://rpc.holosol.xyz/v1/realtime"
KEY = pathlib.Path("/tmp/recovered_key.txt").read_text().strip()
PUB = Ed25519PublicKey.from_public_bytes(bytes.fromhex(json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())["public_key_hex"]))
MODEL = "Qwen/Qwen3.5-0.8B"
PCM_PATH = pathlib.Path("/tmp/holoio_rt24k.pcm")


def canon(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def ensure_pcm() -> bytes:
    if PCM_PATH.exists() and PCM_PATH.stat().st_size > 1000:
        return PCM_PATH.read_bytes()
    wav = pathlib.Path("/tmp/holoio_rt_say.wav")
    subprocess.run(["say", "-o", str(wav), "--file-format=WAVE", "--data-format=LEI16@16000", "hello world this is a voice test"], check=True)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav), "-ar", "24000", "-ac", "1", "-f", "s16le", str(PCM_PATH)], check=True)
    return PCM_PATH.read_bytes()


def verify_receipt(hdr: str | None, core: dict | None, kind_prefix: str = "hr1.") -> bool:
    if not hdr or not hdr.startswith(kind_prefix) or not isinstance(core, dict):
        return False
    try:
        _, kid, pb64, sb64 = hdr.split(".")
        pad = lambda x: x + "=" * (-len(x) % 4)  # noqa: E731
        PUB.verify(base64.urlsafe_b64decode(pad(sb64)), f"hr1.{kid}.{pb64}".encode())
        rc = json.loads(base64.urlsafe_b64decode(pad(pb64)))
        return rc.get("body") == hashlib.sha256(canon(core)).hexdigest() and rc.get("slot", 0) > 0
    except Exception:
        return False


def raw(method: str, path: str, body: bytes | None = None, headers: dict | None = None):
    h = {"User-Agent": "holoio-realtime-conformance/1"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(BASE + path, data=body, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()


async def webrtc_session() -> dict:
    from aiortc import RTCPeerConnection, RTCConfiguration, RTCSessionDescription
    pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    channel = pc.createDataChannel("oai-events")
    events: list[dict] = []
    inbox: asyncio.Queue = asyncio.Queue()
    opened = asyncio.Event()

    @channel.on("open")
    def _open():
        opened.set()

    @channel.on("message")
    def _msg(message):
        try:
            rawm = message if isinstance(message, str) else message.decode("utf-8", "replace")
            inbox.put_nowait(json.loads(rawm))
        except Exception:
            pass

    offer = await pc.createOffer()
    await pc.setLocalDescription(offer)
    # wait for local ICE gathering (host candidates included)
    deadline = time.time() + 3.0
    while time.time() < deadline and "a=candidate" not in (pc.localDescription.sdp or ""):
        await asyncio.sleep(0.05)
    st, h, body = await asyncio.get_running_loop().run_in_executor(
        None, raw, "POST", "/v1/realtime/calls?model=" + MODEL.replace("/", "%2F"), pc.localDescription.sdp.encode(), {"Content-Type": "application/sdp", "Authorization": "Bearer " + KEY})
    info = {"http_status": st, "content_type": h.get("content-type"), "adapter": h.get("x-holoio-adapter"), "answer_sdp_prefix": body[:20].decode("utf-8", "replace")}
    if st != 200 or "v=0" not in body.decode("utf-8", "replace"):
        await pc.close()
        info["error"] = body[:300].decode("utf-8", "replace")
        return info
    await pc.setRemoteDescription(RTCSessionDescription(sdp=body.decode("utf-8", "replace"), type="answer"))
    try:
        await asyncio.wait_for(opened.wait(), timeout=20.0)
    except asyncio.TimeoutError:
        info["error"] = "data channel did not open"
        await pc.close()
        return info

    async def next_event(timeout: float = 60.0) -> dict:
        return await asyncio.wait_for(inbox.get(), timeout=timeout)

    async def wait_for(typ: str, timeout: float = 60.0) -> dict:
        end = time.time() + timeout
        while time.time() < end:
            ev = await next_event(max(0.5, end - time.time()))
            events.append(ev)
            if ev.get("type") == typ:
                return ev
        raise TimeoutError(typ)

    created = await wait_for("session.created", 10)
    info["session_model"] = (created.get("session") or {}).get("model")
    channel.send(json.dumps({"type": "session.update", "session": {"instructions": "Reply in under 8 words."}}))
    updated = await wait_for("session.updated", 10)
    info["updated_instructions"] = (updated.get("session") or {}).get("instructions")
    pcm = ensure_pcm()
    for i in range(0, min(len(pcm), 48000), 4800):
        channel.send(json.dumps({"type": "input_audio_buffer.append", "audio": base64.b64encode(pcm[i:i + 4800]).decode()}))
    channel.send(json.dumps({"type": "input_audio_buffer.commit"}))
    tr = await wait_for("conversation.item.input_audio_transcription.completed", 90)
    info["transcript"] = tr.get("transcript")
    channel.send(json.dumps({"type": "response.create", "response": {"modalities": ["text", "audio"]}}))
    done = await wait_for("response.done", 90)
    info["done_status"] = (done.get("response") or {}).get("status")
    info["audio_delta_events"] = sum(1 for e in events if e.get("type") == "response.audio.delta")
    info["audio_bytes"] = int((done.get("holoio_receipt_core") or {}).get("audio_bytes") or 0)
    info["reply_texts"] = [c.get("text") or c.get("transcript") for o in (done.get("response") or {}).get("output", []) for c in o.get("content", [])]
    info["receipt_core_present"] = isinstance(done.get("holoio_receipt_core"), dict)
    info["receipt_ok"] = verify_receipt(done.get("holoio_receipt"), done.get("holoio_receipt_core"))
    channel.send(json.dumps({"type": "input_audio_buffer.append", "audio": "not!!base64"}))
    err = await wait_for("error", 10)
    info["error_event_code"] = ((err.get("error") or {}).get("code"))
    await pc.close()
    return info


def main() -> int:
    ev = {"schema": "holoio/realtime-conformance/1", "generated_unix": int(time.time()), "checks": {}, "details": {}}
    c = ev["checks"]
    pcm = ensure_pcm()

    # ---- WebSocket /v1/realtime ----
    try:
        ws = websocket.create_connection(WS_URL + "?model=" + MODEL, header=["Authorization: Bearer " + KEY, "User-Agent: holoio-realtime-conformance/1"], timeout=90)
        created = json.loads(ws.recv())
        ws.send(json.dumps({"type": "session.update", "session": {"instructions": "Reply in under 8 words."}}))
        updated = json.loads(ws.recv())
        chunk_size = 4800
        for i in range(0, len(pcm), chunk_size):
            ws.send(json.dumps({"type": "input_audio_buffer.append", "audio": base64.b64encode(pcm[i:i + chunk_size]).decode()}))
        ws.send(json.dumps({"type": "input_audio_buffer.commit"}))
        seen = []
        transcript = None
        deadline = time.time() + 90
        while time.time() < deadline:
            m = json.loads(ws.recv())
            seen.append(m)
            if m.get("type") == "conversation.item.input_audio_transcription.completed":
                transcript = m.get("transcript")
                break
        ws.send(json.dumps({"type": "response.create", "response": {"modalities": ["text", "audio"]}}))
        done = None
        audio_deltas = 0; text_deltas = 0
        while time.time() < deadline:
            m = json.loads(ws.recv())
            seen.append(m)
            if m.get("type") == "response.audio.delta":
                audio_deltas += 1
            if m.get("type") == "response.output_text.delta":
                text_deltas += 1
            if m.get("type") == "response.done":
                done = m
                break
        ws.send(json.dumps({"type": "definitely_not_a_real_event"}))
        err = None
        while time.time() < deadline:
            m = json.loads(ws.recv())
            if m.get("type") == "error":
                err = m
                break
        ws.close()
        core = (done or {}).get("holoio_receipt_core") or {}
        out_content = [cc for o in ((done or {}).get("response") or {}).get("output", []) for cc in o.get("content", [])]
        reply_text = next((cc.get("text") for cc in out_content if cc.get("text")), "") or ""
        ev["details"]["websocket"] = {
            "created_model": (created.get("session") or {}).get("model"),
            "updated_instructions": (updated.get("session") or {}).get("instructions"),
            "event_types": [m.get("type") for m in seen],
            "transcript": transcript, "reply_text": reply_text, "audio_deltas": audio_deltas, "text_deltas": text_deltas,
            "done_status": ((done or {}).get("response") or {}).get("status"),
            "audio_bytes": core.get("audio_bytes"), "receipt_ok": verify_receipt((done or {}).get("holoio_receipt"), core),
            "error_code": ((err or {}).get("error") or {}).get("code"),
        }
        c["ws_session_created_and_update"] = created.get("type") == "session.created" and (created.get("session") or {}).get("model") == MODEL and updated.get("type") == "session.updated" and (updated.get("session") or {}).get("instructions") == "Reply in under 8 words."
        c["ws_audio_append_commit_transcribe"] = bool(transcript) and "hello" in transcript.lower() and any(m.get("type") == "input_audio_buffer.committed" for m in seen)
        c["ws_response_text_and_audio_deltas"] = done is not None and ((done.get("response") or {}).get("status") == "completed") and audio_deltas >= 1 and text_deltas >= 1 and bool(reply_text.strip()) and int(core.get("audio_bytes") or 0) > 1000
        c["ws_final_receipt_verified"] = verify_receipt((done or {}).get("holoio_receipt"), core)
        c["ws_unknown_event_error"] = bool(err) and ((err.get("error") or {}).get("type") == "invalid_request_error") and ((err.get("error") or {}).get("code") == "unknown_event")
    except Exception as e:
        ev["details"]["websocket_error"] = type(e).__name__ + ": " + str(e)[:300]
        for k in ("ws_session_created_and_update", "ws_audio_append_commit_transcribe", "ws_response_text_and_audio_deltas", "ws_final_receipt_verified", "ws_unknown_event_error"):
            c[k] = False

    # WS missing auth 401
    try:
        websocket.create_connection(WS_URL, timeout=10).close()
        c["ws_missing_auth_401"] = False
    except websocket.WebSocketBadStatusException as e:
        ev["details"]["ws_noauth"] = str(e)[:100]
        c["ws_missing_auth_401"] = int(getattr(e, "status_code", 0)) == 401
    except Exception as e:
        ev["details"]["ws_noauth"] = type(e).__name__ + ": " + str(e)[:100]
        c["ws_missing_auth_401"] = False

    # ---- WebRTC /v1/realtime/calls ----
    st_na, _, _ = raw("POST", "/v1/realtime/calls", b"v=0\r\n", {"Content-Type": "application/sdp"})
    c["webrtc_missing_auth_401"] = st_na == 401
    try:
        info = asyncio.run(webrtc_session())
        ev["details"]["webrtc"] = info
        c["webrtc_sdp_answer_ok"] = info.get("http_status") == 200 and "application/sdp" in (info.get("content_type") or "") and "v=0" in (info.get("answer_sdp_prefix") or "")
        c["webrtc_session_created_and_update"] = info.get("session_model") == MODEL and info.get("updated_instructions") == "Reply in under 8 words."
        c["webrtc_audio_commit_transcribe"] = bool(info.get("transcript")) and "hello" in str(info.get("transcript")).lower()
        c["webrtc_response_audio_receipt"] = info.get("done_status") == "completed" and int(info.get("audio_delta_events") or 0) >= 1 and int(info.get("audio_bytes") or 0) > 1000 and info.get("receipt_ok") is True
        c["webrtc_error_event"] = info.get("error_event_code") == "invalid_audio"
    except Exception as e:
        ev["details"]["webrtc_error"] = type(e).__name__ + ": " + str(e)[:300]
        for k in ("webrtc_sdp_answer_ok", "webrtc_session_created_and_update", "webrtc_audio_commit_transcribe", "webrtc_response_audio_receipt", "webrtc_error_event"):
            c[k] = False

    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "realtime_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all": ev["all_checks_true"], "passed": sum(1 for v in c.values() if v), "total": len(c)}, indent=2))
    print(json.dumps(ev["details"], indent=1)[:2000])
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
