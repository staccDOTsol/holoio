#!/usr/bin/env python3
"""HoloIO streaming audio server (holoio-audio-ws.service, 127.0.0.1:17480).

- Deepgram-style live STT WebSocket: wss://rpc.holosol.xyz/v1/listen?model=nova-2&language=en
  auth: Authorization: Token hs_... or Bearer hs_...; send binary audio frames, then
  {"type":"CloseStream"}; server transcribes with faster-whisper tiny.en greedy and replies
  Results JSON with transcript/words and hr1 Ed25519 receipt over canonical result bytes.
- ElevenLabs-style streaming TTS: POST /v1/text-to-speech/{voice_id} and /stream
  auth: xi-api-key: hs_... or Authorization Bearer; JSON {"text": "..."} -> chunked audio/mpeg
  (or audio/wav if ffmpeg missing) via espeak-ng + ffmpeg, with X-Holo-Receipt over exact body bytes.
- GET /v1/voices voice list, GET /holoio/v1/audio/health.
"""
from __future__ import annotations

import asyncio
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

HERE = pathlib.Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from aiohttp import web, WSMsgType  # noqa: E402

import holoio_openai_adapter as adapter  # noqa: E402
import holoio_mime_server as mime  # noqa: E402

HOST = "127.0.0.1"
PORT = int(os.environ.get("HOLOIO_AUDIO_WS_PORT", "17480"))


def _session(request) -> str:
    auth = request.headers.get("Authorization") or ""
    low = auth.lower()
    if low.startswith("token "):
        tok = auth.split(" ", 1)[1].strip()
        if adapter.SESSION_RE.match(tok):
            return tok
    if low.startswith("bearer "):
        tok = auth.split(" ", 1)[1].strip()
        if adapter.SESSION_RE.match(tok):
            return tok
    for h in ("xi-api-key", "x-holosol-session"):
        tok = (request.headers.get(h) or "").strip()
        if adapter.SESSION_RE.match(tok):
            return tok
    tok = (request.query.get("key") or "").strip()
    if adapter.SESSION_RE.match(tok):
        return tok
    return ""


def _patch_av():
    try:
        import av as _av
        if not getattr(_av.open, "_holoio_compat", False):
            _orig = _av.open
            def _open_compat(*a, **kw):
                kw.pop("metadata_errors", None)
                return _orig(*a, **kw)
            _open_compat._holoio_compat = True
            _av.open = _open_compat
    except Exception:
        pass


async def _transcribe_bytes(data: bytes, suffix: str = ".wav") -> dict:
    _patch_av()
    with tempfile.NamedTemporaryFile("wb", suffix=suffix, delete=False, dir="/tmp") as f:
        f.write(data); path = f.name
    try:
        def work():
            from faster_whisper.audio import decode_audio
            audio = decode_audio(path, sampling_rate=16000)
            model = mime.asr_model()
            segs, info = model.transcribe(audio, beam_size=1, temperature=0.0, vad_filter=False, condition_on_previous_text=False)
            seg_list = [{"start": round(float(s.start), 3), "end": round(float(s.end), 3), "text": s.text.strip()} for s in segs]
            text = " ".join(s["text"] for s in seg_list).strip()
            words = []
            for s in segs:
                toks = s.text.strip().split()
                if not toks:
                    continue
                span = max(0.001, float(s.end) - float(s.start))
                step = span / len(toks)
                for i, w in enumerate(toks):
                    words.append({"word": w, "start": round(float(s.start) + i * step, 3), "end": round(float(s.start) + (i + 1) * step, 3), "confidence": 0.9})
            return text, seg_list, words, float(getattr(info, "duration", 0.0) or 0.0), getattr(info, "language", "en")
        return await asyncio.get_running_loop().run_in_executor(None, work)
    finally:
        try: os.unlink(path)
        except OSError: pass


async def listen(request):
    session = _session(request)
    if not session:
        return web.json_response({"error": {"code": "missing_api_key", "message": "Provide Authorization: Token hs_... or Bearer hs_..."}}, status=401)
    ws = web.WebSocketResponse(max_msg_size=16 * 1024 * 1024)
    await ws.prepare(request)
    audio = bytearray()
    closed = False
    try:
        async for msg in ws:
            if msg.type == WSMsgType.BINARY:
                if len(audio) + len(msg.data) > 10 * 1024 * 1024:
                    await ws.send_json({"type": "Error", "message": "audio exceeds 10MB cap"})
                    break
                audio.extend(msg.data)
                # interim keepalive-style acknowledgement
                await ws.send_json({"type": "SpeechStarted", "channel": [0, 1], "timestamp": round(time.time(), 3)})
                continue
            if msg.type == WSMsgType.TEXT:
                try:
                    j = json.loads(msg.data)
                except Exception:
                    await ws.send_json({"type": "Error", "message": "invalid JSON"})
                    continue
                if j.get("type") == "KeepAlive":
                    await ws.send_json({"type": "KeepAlive"})
                    continue
                if j.get("type") == "CloseStream":
                    closed = True
                    t0 = time.time()
                    if not audio:
                        await ws.send_json({"type": "Error", "message": "no audio received"})
                        break
                    try:
                        text, segments, words, duration, lang = await _transcribe_bytes(bytes(audio))
                    except Exception as e:
                        await ws.send_json({"type": "Error", "message": "transcription failed: " + str(e)[:200]})
                        break
                    rid = str(uuid.uuid4())
                    slot = await asyncio.get_running_loop().run_in_executor(None, adapter.finalized_slot)
                    text_sha = adapter.sha256_hex(text)
                    result_core = {
                        "type": "Results", "channel_index": [0, 1], "duration": round(duration, 3), "start": 0.0,
                        "is_final": True, "speech_final": True, "channel": {"alternatives": [{"transcript": text, "confidence": 0.9, "words": words}]},
                        "metadata": {"request_id": rid, "model_info": {"name": "nova-2", "version": "holoio-faster-whisper-tiny.en", "arch": "tiny.en"}, "language": lang},
                    }
                    receipt = None
                    if slot > 0:
                        canon = adapter.canonical_json(result_core)
                        receipt, _rc = adapter.make_receipt_header(canon, adapter.sha256_hex(bytes(audio)), text_sha, "deepgram-nova-2", "faster-whisper-tiny.en", slot)
                    out = dict(result_core)
                    out["holoio_receipt"] = receipt
                    out["transcript_sha256"] = text_sha
                    await ws.send_json(out)
                    await ws.send_json({"type": "Metadata", "request_id": rid, "transaction_key": "holoio-audio-ws/1", "sha256": adapter.sha256_hex(bytes(audio)), "duration": round(duration, 3), "channels": 1, "models": ["tiny.en"], "latency_ms": round((time.time() - t0) * 1000, 2), "language": lang})
                    break
                await ws.send_json({"type": "Error", "message": "unsupported message type: " + str(j.get("type"))})
        if not closed and not ws.closed:
            await ws.close()
    except Exception:
        try:
            await ws.close()
        except Exception:
            pass
    return ws


def _synthesize(text: str, fmt: str) -> tuple[bytes, str]:
    wav_path = None; out_path = None
    try:
        with tempfile.NamedTemporaryFile("wb", suffix=".wav", delete=False, dir="/tmp") as f:
            wav_path = f.name
        p = subprocess.run(["espeak-ng", "-w", wav_path, "-s", "150", "-v", "en-us", text], capture_output=True, timeout=20)
        if p.returncode != 0:
            raise ValueError("espeak-ng failed")
        data = open(wav_path, "rb").read()
        if fmt == "wav" or not shutil.which("ffmpeg"):
            return data, "audio/wav"
        out_path = wav_path + ".mp3"
        p2 = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", wav_path, "-codec:a", "libmp3lame", "-q:a", "4", out_path], capture_output=True, timeout=20)
        if p2.returncode != 0:
            raise ValueError("mp3 encode failed")
        return open(out_path, "rb").read(), "audio/mpeg"
    finally:
        for pth in (wav_path, out_path):
            if pth:
                try: os.unlink(pth)
                except OSError: pass


async def tts(request):
    session = _session(request)
    if not session:
        return web.json_response({"error": {"code": "missing_api_key", "message": "Provide xi-api-key: hs_... or Authorization: Bearer hs_..."}}, status=401)
    try:
        req = await request.json()
        text = str(req.get("text") or "").strip()
        if not text or len(text) > 2000:
            raise ValueError("text string required (1..2000 chars)")
        fmt = str(req.get("output_format") or "mp3_44100_128")
        fmt = "wav" if fmt.startswith("wav") else "mp3"
    except Exception as e:
        return web.json_response({"error": {"code": "invalid_request", "message": str(e)[:200]}}, status=400)
    slot = await asyncio.get_running_loop().run_in_executor(None, adapter.finalized_slot)
    if slot <= 0:
        return web.json_response({"error": {"code": "receipt_slot_unavailable", "message": "Finalized Solana slot unavailable"}}, status=503)
    try:
        audio, ct = await asyncio.get_running_loop().run_in_executor(None, _synthesize, text, fmt)
    except Exception as e:
        return web.json_response({"error": {"code": "tts_failed", "message": str(e)[:200]}}, status=500)
    in_sha = adapter.sha256_hex(adapter.canonical_json({"text": text, "voice_id": request.match_info.get("voice_id", ""), "format": fmt}))
    out_sha = adapter.sha256_hex(audio)
    hdr, _rc = adapter.make_receipt_header(audio, in_sha, out_sha, "elevenlabs-style-tts", "espeak-ng-en-us", slot)
    resp = web.StreamResponse(status=200, headers={"Content-Type": ct, "X-Holo-Receipt": hdr, "X-Holoio-Adapter": "elevenlabs-style-tts",
                                                   "Cache-Control": "no-store", "Access-Control-Allow-Origin": "*", "Access-Control-Expose-Headers": "X-Holo-Receipt, X-Holoio-Adapter"})
    if request.path.endswith("/stream"):
        await resp.prepare(request)
        chunk = 8192
        for i in range(0, len(audio), chunk):
            await resp.write(audio[i:i + chunk])
        await resp.write_eof()
        return resp
    resp = web.Response(body=audio, headers={"Content-Type": ct, "X-Holo-Receipt": hdr, "X-Holoio-Adapter": "elevenlabs-style-tts",
                                             "Cache-Control": "no-store", "Access-Control-Allow-Origin": "*", "Access-Control-Expose-Headers": "X-Holo-Receipt, X-Holoio-Adapter"})
    return resp


async def voices(request):
    body = json.dumps({"voices": [{"voice_id": "holoio-espeak-en-us", "name": "HoloIO espeak en-us", "category": "premade", "description": "espeak-ng en-us local TTS"}], "has_more": False}, separators=(",", ":")).encode()
    headers = {"X-Holoio-Adapter": "elevenlabs-style-tts"}
    slot = await asyncio.get_running_loop().run_in_executor(None, adapter.finalized_slot)
    if slot > 0:
        hdr, _ = adapter.make_receipt_header(body, adapter.sha256_hex("/v1/voices"), adapter.sha256_hex(body), "elevenlabs-style-tts", "espeak-ng-en-us", slot)
        headers["X-Holo-Receipt"] = hdr
    return web.Response(body=body, content_type="application/json", headers=headers)


async def health(request):
    body = json.dumps({"ok": True, "service": "holoio-audio-ws/1", "endpoints": ["/v1/listen", "/v1/text-to-speech/{voice_id}", "/v1/text-to-speech/{voice_id}/stream", "/v1/voices"], "stt": "faster-whisper tiny.en greedy", "tts": "espeak-ng en-us + ffmpeg mp3"}, separators=(",", ":")).encode()
    headers = {"X-Holoio-Adapter": "holoio-audio-ws"}
    slot = await asyncio.get_running_loop().run_in_executor(None, adapter.finalized_slot)
    if slot > 0:
        hdr, _ = adapter.make_receipt_header(body, adapter.sha256_hex("/holoio/v1/audio-ws/health"), adapter.sha256_hex(body), "holoio-audio-ws", "holoio-audio-ws", slot)
        headers["X-Holo-Receipt"] = hdr
    return web.Response(body=body, content_type="application/json", headers=headers)


def make_app():
    app = web.Application(client_max_size=16 * 1024 * 1024)
    app.router.add_get("/v1/listen", listen)
    app.router.add_post("/v1/text-to-speech/{voice_id}", tts)
    app.router.add_post("/v1/text-to-speech/{voice_id}/stream", tts)
    app.router.add_get("/v1/voices", voices)
    app.router.add_get("/holoio/v1/audio-ws/health", health)
    return app


if __name__ == "__main__":
    web.run_app(make_app(), host=HOST, port=PORT, print=None)
