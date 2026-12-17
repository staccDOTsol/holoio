#!/usr/bin/env python3
"""Streaming audio conformance: Deepgram-style WebSocket STT + ElevenLabs-style streaming TTS."""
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
BASE = "https://rpc.holosol.xyz"
PUB = Ed25519PublicKey.from_public_bytes(bytes.fromhex(json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())["public_key_hex"]))


def raw(method: str, path: str, body: bytes | None = None, headers: dict | None = None):
    h = {"User-Agent": "holoio-audio-stream-conformance/1", "Accept": "application/json, audio/mpeg, audio/wav"}
    if body is not None:
        h["Content-Type"] = "application/json"
    if headers:
        h.update(headers)
    req = urllib.request.Request(BASE + path, data=body, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()


def verify(hdr: str | None, data: bytes) -> dict:
    if not hdr or not hdr.startswith("hr1."):
        return {"ok": False}
    try:
        _, kid, pb64, sb64 = hdr.split(".")
        pad = lambda x: x + "=" * (-len(x) % 4)  # noqa: E731
        PUB.verify(base64.urlsafe_b64decode(pad(sb64)), f"hr1.{kid}.{pb64}".encode())
        rc = json.loads(base64.urlsafe_b64decode(pad(pb64)))
        return {"ok": rc.get("body") == hashlib.sha256(data).hexdigest() and rc.get("slot", 0) > 0, "slot": rc.get("slot")}
    except Exception as e:
        return {"ok": False, "error": str(e)[:120]}


def canon(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def multipart(file_bytes: bytes, filename="tts.mp3", fields=None, ct="audio/mpeg"):
    bound = "----holoioStreamAudioBoundary55"
    parts = []
    for k, v in (fields or {"model": "whisper-1"}).items():
        parts.append(f"--{bound}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
    parts.append(f"--{bound}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\nContent-Type: {ct}\r\n\r\n".encode() + file_bytes + b"\r\n")
    parts.append(f"--{bound}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={bound}"


def main() -> int:
    ev = {"schema": "holoio/streaming-audio-conformance/1", "generated_unix": int(time.time()), "checks": {}, "details": {}}
    c = ev["checks"]
    wav_path = pathlib.Path("/tmp/holoio_asr.wav")
    if not wav_path.exists():
        import subprocess
        subprocess.run(["say", "-o", str(wav_path), "--file-format=WAVE", "--data-format=LEI16@16000", "hello world this is a test of the holoio pipeline"], check=False)
    wav_data = wav_path.read_bytes()

    # Deepgram-style WebSocket STT
    try:
        ws = websocket.create_connection("wss://rpc.holosol.xyz/v1/listen?model=nova-2&language=en&encoding=linear16&sample_rate=16000",
                                         header=["Authorization: Token " + KEY, "User-Agent: holoio-stream-conformance/1"], timeout=60)
        ws.send_binary(wav_data)
        early = json.loads(ws.recv())
        ws.send(json.dumps({"type": "CloseStream"}))
        msgs = []
        deadline = time.time() + 60
        while time.time() < deadline:
            ws.settimeout(max(1.0, deadline - time.time()))
            try:
                m = json.loads(ws.recv())
            except Exception:
                break
            msgs.append(m)
            if m.get("type") == "Metadata":
                break
        ws.close()
        results = next((m for m in msgs if m.get("type") == "Results"), None)
        meta = next((m for m in msgs if m.get("type") == "Metadata"), None)
        text = ""
        if results:
            alts = ((results.get("channel") or {}).get("alternatives") or [{}])
            text = (alts[0].get("transcript") or "")
        rec = {"ok": False}
        if results:
            core = {k: v for k, v in results.items() if k not in ("holoio_receipt", "transcript_sha256")}
            rec = verify(results.get("holoio_receipt"), canon(core))
            rec["transcript_sha_ok"] = results.get("transcript_sha256") == hashlib.sha256(text.encode()).hexdigest()
        ev["details"]["deepgram_ws"] = {"early_type": early.get("type"), "types": [m.get("type") for m in msgs], "transcript": text[:160], "receipt": rec, "metadata": meta}
        c["deepgram_ws_connect_early_event"] = early.get("type") == "SpeechStarted"
        c["deepgram_ws_transcript"] = bool(results) and results.get("is_final") is True and ("hello" in text.lower() or "world" in text.lower()) and "test" in text.lower()
        c["deepgram_ws_receipt"] = bool(rec.get("ok")) and bool(rec.get("transcript_sha_ok"))
        c["deepgram_ws_metadata"] = bool(meta) and meta.get("type") == "Metadata" and len(str(meta.get("sha256") or "")) == 64
    except Exception as e:
        ev["details"]["deepgram_ws_error"] = type(e).__name__ + ": " + str(e)[:250]
        for k in ("deepgram_ws_connect_early_event", "deepgram_ws_transcript", "deepgram_ws_receipt", "deepgram_ws_metadata"):
            c[k] = False
    # missing auth WS
    try:
        ws_no = websocket.create_connection("wss://rpc.holosol.xyz/v1/listen", timeout=15)
        ws_no.close()
        c["deepgram_ws_missing_auth_401"] = False
    except websocket.WebSocketBadStatusException as e:
        ev["details"]["deepgram_ws_noauth"] = str(e)[:120]
        c["deepgram_ws_missing_auth_401"] = int(getattr(e, "status_code", 0)) == 401
    except Exception as e:
        ev["details"]["deepgram_ws_noauth"] = type(e).__name__ + ": " + str(e)[:120]
        c["deepgram_ws_missing_auth_401"] = False

    # ElevenLabs-style streaming TTS (stream endpoint)
    tts_body = json.dumps({"text": "hello world this is a streaming voice test", "model_id": "eleven_multilingual_v2"}).encode()
    st, h, audio = raw("POST", "/v1/text-to-speech/holoio-espeak-en-us/stream", tts_body, {"xi-api-key": KEY})
    rec = verify(h.get("x-holo-receipt"), audio)
    ev["details"]["elevenlabs_stream"] = {"status": st, "ct": h.get("content-type"), "bytes": len(audio), "receipt": rec, "mp3_head": audio[:4].hex()}
    c["elevenlabs_stream_tts"] = st == 200 and "audio/" in (h.get("content-type") or "") and len(audio) > 1000 and rec.get("ok") is True
    # non-stream endpoint
    st2, h2, audio2 = raw("POST", "/v1/text-to-speech/holoio-espeak-en-us", tts_body, {"xi-api-key": KEY})
    rec2 = verify(h2.get("x-holo-receipt"), audio2)
    ev["details"]["elevenlabs_nonstream"] = {"status": st2, "ct": h2.get("content-type"), "bytes": len(audio2), "receipt": rec2}
    c["elevenlabs_nonstream_tts"] = st2 == 200 and "audio/" in (h2.get("content-type") or "") and len(audio2) > 1000 and rec2.get("ok") is True
    # TTS stream audio -> STT roundtrip
    ext = ".mp3" if "mpeg" in (h.get("content-type") or "") else ".wav"
    mp, ct = multipart(audio, "tts" + ext, {"model": "whisper-1"}, "audio/mpeg" if ext == ".mp3" else "audio/wav")
    st3, h3, rawb3 = raw("POST", "/v1/audio/transcriptions", mp, {"Authorization": "Bearer " + KEY, "Content-Type": ct})
    try:
        jt = json.loads(rawb3) if st3 == 200 else {}
    except Exception:
        jt = {}
    rt = (jt.get("text") or "").lower()
    ev["details"]["stream_roundtrip"] = {"status": st3, "text": rt[:160], "receipt": verify(h3.get("x-holo-receipt"), rawb3)}
    c["elevenlabs_stream_to_stt_roundtrip"] = st3 == 200 and ("hello" in rt or "world" in rt) and verify(h3.get("x-holo-receipt"), rawb3).get("ok") is True

    # voices list
    st4, h4, rawb4 = raw("GET", "/v1/voices")
    try:
        vj = json.loads(rawb4) if st4 == 200 else {}
    except Exception:
        vj = {}
    c["voices_list_receipt"] = st4 == 200 and len(vj.get("voices") or []) >= 1 and verify(h4.get("x-holo-receipt"), rawb4).get("ok") is True

    # errors
    st5, _, _ = raw("POST", "/v1/text-to-speech/holoio-espeak-en-us/stream", tts_body)
    st6, _, _ = raw("POST", "/v1/text-to-speech/holoio-espeak-en-us/stream", json.dumps({}).encode(), {"xi-api-key": KEY})
    ev["details"]["errors"] = {"tts_no_auth": st5, "tts_missing_text": st6}
    c["elevenlabs_error_shapes"] = st5 == 401 and st6 == 400

    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "audio_streaming_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all": ev["all_checks_true"], "passed": sum(1 for v in c.values() if v), "total": len(c)}, indent=2))
    print(json.dumps({k: ev["details"].get(k) for k in ("deepgram_ws", "elevenlabs_stream", "stream_roundtrip")}, indent=1)[:1400])
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
