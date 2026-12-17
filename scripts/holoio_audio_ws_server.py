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
import base64
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
import wave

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
    body = json.dumps({"ok": True, "service": "holoio-audio-ws/1", "endpoints": ["/v1/listen", "/v1/realtime", "/v1/realtime/calls", "/v1/text-to-speech/{voice_id}", "/v1/text-to-speech/{voice_id}/stream", "/v1/voices"], "stt": "faster-whisper tiny.en greedy", "tts": "espeak-ng en-us + ffmpeg mp3"}, separators=(",", ":")).encode()
    headers = {"X-Holoio-Adapter": "holoio-audio-ws"}
    slot = await asyncio.get_running_loop().run_in_executor(None, adapter.finalized_slot)
    if slot > 0:
        hdr, _ = adapter.make_receipt_header(body, adapter.sha256_hex("/holoio/v1/audio-ws/health"), adapter.sha256_hex(body), "holoio-audio-ws", "holoio-audio-ws", slot)
        headers["X-Holo-Receipt"] = hdr
    return web.Response(body=body, content_type="application/json", headers=headers)


# ---------------------------------------------------------------------------
# OpenAI Realtime-style sessions: WebSocket /v1/realtime and WebRTC /v1/realtime/calls
# ---------------------------------------------------------------------------
_RT_PEERS: dict[str, dict] = {}
_rtc_port_cycle = None


def _install_rtc_udp_range(lo: int = 20000, hi: int = 20099) -> None:
    global _rtc_port_cycle
    if _rtc_port_cycle is not None:
        return
    import itertools
    _rtc_port_cycle = itertools.cycle(range(lo, hi + 1))
    orig = asyncio.BaseEventLoop.create_datagram_endpoint
    if getattr(orig, "_holoio_ranged", False):
        return

    async def ranged(self, protocol_factory, local_addr=None, *args, **kwargs):
        if isinstance(local_addr, tuple) and len(local_addr) == 2 and local_addr[1] == 0:
            for _ in range(hi - lo + 1):
                p = next(_rtc_port_cycle)
                try:
                    return await orig(self, protocol_factory, local_addr=(local_addr[0], p), *args, **kwargs)
                except OSError:
                    continue
        return await orig(self, protocol_factory, local_addr=local_addr, *args, **kwargs)

    ranged._holoio_ranged = True
    asyncio.BaseEventLoop.create_datagram_endpoint = ranged


def _pcm16_to_wav(pcm: bytes, sample_rate: int = 24000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sample_rate)
        w.writeframes(pcm)
    return buf.getvalue()


def _synthesize_pcm16(text: str, sample_rate: int = 24000) -> bytes:
    if not text.strip():
        return b""
    wav_path = None; raw_path = None
    try:
        with tempfile.NamedTemporaryFile("wb", suffix=".wav", delete=False, dir="/tmp") as f:
            wav_path = f.name
        p = subprocess.run(["espeak-ng", "-w", wav_path, "-s", "160", "-v", "en-us", text], capture_output=True, timeout=20)
        if p.returncode != 0:
            raise ValueError("espeak-ng failed")
        if shutil.which("ffmpeg"):
            raw_path = wav_path + ".pcm"
            p2 = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", wav_path, "-ar", str(sample_rate), "-ac", "1", "-f", "s16le", raw_path], capture_output=True, timeout=20)
            if p2.returncode != 0:
                raise ValueError("ffmpeg pcm conversion failed")
            return open(raw_path, "rb").read()
        with wave.open(wav_path, "rb") as w:
            return w.readframes(w.getnframes())
    finally:
        for pth in (wav_path, raw_path):
            if pth:
                try: os.unlink(pth)
                except OSError: pass


def _rt_session_obj(session_id: str, model: str, cfg: dict | None = None) -> dict:
    cfg = cfg or {}
    obj = {
        "id": session_id, "object": "realtime.session", "model": model,
        "modalities": ["text", "audio"], "instructions": "", "voice": "holoio-espeak-en-us",
        "input_audio_format": "pcm16", "output_audio_format": "pcm16",
        "input_audio_transcription": {"model": "whisper-1"}, "turn_detection": None,
        "tools": [], "tool_choice": "auto", "temperature": 0.8, "max_response_output_tokens": "inf",
    }
    for k in ("modalities", "instructions", "voice", "input_audio_format", "output_audio_format",
              "input_audio_transcription", "turn_detection", "tools", "tool_choice", "temperature",
              "max_response_output_tokens", "speed"):
        if k in cfg and cfg[k] is not None:
            obj[k] = cfg[k]
    return obj


class RealtimeSession:
    def __init__(self, send, session_key: str, model: str, transport: str, cfg: dict | None = None):
        self.send = send  # async callable(dict)
        self.session_key = session_key
        self.model = model or "holoio-realtime-1"
        self.transport = transport
        self.session_id = "sess_" + uuid.uuid4().hex[:24]
        self.cfg = _rt_session_obj(self.session_id, self.model, cfg)
        self.audio = bytearray()
        self.pending_item_id: str | None = None
        self.previous_item_id: str | None = None
        self.conversation: list[dict] = []
        self.audio_started = False

    async def emit(self, typ: str, **fields) -> None:
        ev = {"event_id": "event_" + uuid.uuid4().hex[:24], "type": typ}
        ev.update(fields)
        await self.send(ev)

    async def start(self) -> None:
        await self.emit("session.created", session=self.cfg)

    async def handle(self, msg: dict) -> None:
        typ = str(msg.get("type") or "")
        if typ == "session.update":
            upd = msg.get("session") if isinstance(msg.get("session"), dict) else {}
            for k in ("modalities", "instructions", "voice", "input_audio_format", "output_audio_format",
                      "input_audio_transcription", "turn_detection", "tools", "tool_choice", "temperature",
                      "max_response_output_tokens", "speed", "model"):
                if k in upd and upd[k] is not None:
                    if k == "model":
                        self.model = str(upd[k]); self.cfg["model"] = self.model
                    else:
                        self.cfg[k] = upd[k]
            await self.emit("session.updated", session=self.cfg)
            return
        if typ == "input_audio_buffer.append":
            b64 = msg.get("audio")
            if not isinstance(b64, str):
                await self._err("invalid_request_error", "invalid_audio", "audio must be base64 PCM16 string"); return
            try:
                chunk = base64.b64decode(b64, validate=True)
            except Exception:
                await self._err("invalid_request_error", "invalid_audio", "audio is not valid base64"); return
            if len(self.audio) + len(chunk) > 10 * 1024 * 1024:
                await self._err("invalid_request_error", "audio_too_large", "input audio exceeds 10MB cap"); return
            if self.pending_item_id is None:
                self.pending_item_id = "item_" + uuid.uuid4().hex[:24]
                self.audio_started = False
            self.audio.extend(chunk)
            if not self.audio_started and len(chunk) > 0:
                self.audio_started = True
                await self.emit("input_audio_buffer.speech_started", item_id=self.pending_item_id, audio_start_ms=0)
            return
        if typ == "input_audio_buffer.clear":
            self.audio.clear(); self.pending_item_id = None; self.audio_started = False
            await self.emit("input_audio_buffer.cleared")
            return
        if typ == "input_audio_buffer.commit":
            if not self.audio:
                await self._err("invalid_request_error", "input_audio_buffer_empty", "input_audio_buffer is empty"); return
            item_id = self.pending_item_id or ("item_" + uuid.uuid4().hex[:24])
            pcm = bytes(self.audio)
            self.audio.clear(); self.pending_item_id = None; self.audio_started = False
            try:
                text, segments, words, duration, lang = await _transcribe_bytes(_pcm16_to_wav(pcm), ".wav")
            except Exception as e:
                await self._err("server_error", "transcription_failed", str(e)[:200]); return
            if not (duration and duration > 0):
                duration = len(pcm) / 48000.0
            await self.emit("input_audio_buffer.speech_stopped", item_id=item_id, audio_end_ms=int(duration * 1000))
            await self.emit("input_audio_buffer.committed", item_id=item_id, previous_item_id=self.previous_item_id)
            item = {"id": item_id, "object": "realtime.item", "type": "message", "status": "completed", "role": "user",
                    "content": [{"type": "input_audio", "transcript": text}]}
            self.conversation.append({"item_id": item_id, "role": "user", "text": text, "item": item})
            self.previous_item_id = item_id
            await self.emit("conversation.item.created", previous_item_id=None if len(self.conversation) == 1 else self.conversation[-2]["item_id"], item=item)
            await self.emit("conversation.item.input_audio_transcription.completed", item_id=item_id, content=text, transcript=text)
            return
        if typ == "conversation.item.create":
            item = msg.get("item") if isinstance(msg.get("item"), dict) else {}
            role = str(item.get("role") or "user")
            texts = []
            for c in item.get("content") or []:
                if isinstance(c, dict) and isinstance(c.get("text"), str):
                    texts.append(c["text"])
            text = "\n".join(texts)
            item_id = str(item.get("id") or ("item_" + uuid.uuid4().hex[:24]))
            full = {"id": item_id, "object": "realtime.item", "type": str(item.get("type") or "message"), "status": "completed", "role": role,
                    "content": item.get("content") or [{"type": "input_text", "text": text}]}
            prev = self.previous_item_id
            self.conversation.append({"item_id": item_id, "role": role, "text": text, "item": full})
            self.previous_item_id = item_id
            await self.emit("conversation.item.created", previous_item_id=prev, item=full)
            return
        if typ == "conversation.item.delete":
            iid = msg.get("item_id")
            before = len(self.conversation)
            self.conversation = [x for x in self.conversation if x["item_id"] != iid]
            if len(self.conversation) == before:
                await self._err("invalid_request_error", "item_not_found", "conversation item not found"); return
            await self.emit("conversation.item.deleted", item_id=iid)
            return
        if typ == "response.create":
            await self.create_response(msg.get("response") if isinstance(msg.get("response"), dict) else {})
            return
        if typ in ("response.cancel",):
            await self.emit("response.done", response={"id": "resp_" + uuid.uuid4().hex[:20], "object": "realtime.response", "status": "cancelled", "status_details": {"type": "cancelled"}, "output": []})
            return
        if typ in ("input_audio_buffer.append_vad",):
            await self._err("invalid_request_error", "unsupported_event", "append_vad is not supported"); return
        await self._err("invalid_request_error", "unknown_event", "Unsupported event type: " + typ)

    async def _err(self, etype: str, code: str, message: str) -> None:
        await self.emit("error", error={"type": etype, "code": code, "message": message[:300], "param": None, "event_id": None})

    async def create_response(self, rcfg: dict) -> None:
        instructions = str(rcfg.get("instructions") or self.cfg.get("instructions") or "").strip()
        messages = []
        if instructions:
            messages.append({"role": "system", "content": instructions})
        for c in self.conversation:
            if c.get("text"):
                messages.append({"role": c["role"] if c["role"] in ("user", "assistant", "system") else "user", "content": c["text"]})
        if not messages:
            messages = [{"role": "user", "content": "Hello"}]
        modalities = rcfg.get("modalities") or self.cfg.get("modalities") or ["text", "audio"]
        if not isinstance(modalities, list):
            modalities = ["text", "audio"]
        has_audio = "audio" in modalities
        has_text = "text" in modalities
        max_tokens = int(rcfg.get("max_output_tokens") or os.environ.get("HOLOIO_REALTIME_MAX_TOKENS", "128"))
        response_id = "resp_" + uuid.uuid4().hex[:24]
        item_id = "item_" + uuid.uuid4().hex[:24]
        rbase = {"id": response_id, "object": "realtime.response", "created_at": int(time.time()), "status": "in_progress",
                 "status_details": None, "output": [], "conversation_id": None, "modalities": modalities,
                 "voice": rcfg.get("voice") or self.cfg.get("voice"), "output_audio_format": rcfg.get("output_audio_format") or self.cfg.get("output_audio_format"), "usage": None, "metadata": None}
        await self.emit("response.created", response=rbase)
        try:
            slot = await asyncio.get_running_loop().run_in_executor(None, adapter.finalized_slot)
            if slot <= 0:
                raise RuntimeError("finalized slot unavailable")
            chat_model = str(rcfg.get("model") or self.model or "")
            low_cm = chat_model.lower()
            if (not chat_model) or low_cm.startswith("gpt-") or low_cm.startswith("holoio-realtime") or low_cm in ("realtime", "default"):
                chat_model = str(os.environ.get("HOLOIO_REALTIME_MODEL") or "")
                if not chat_model and getattr(adapter, "holowire_nvidia", None) is not None:
                    try:
                        fam = adapter.holowire_nvidia.discover_models()
                        chat_model = fam[0]["id"] if fam else ""
                    except Exception:
                        chat_model = ""
                if not chat_model:
                    chat_model = adapter.DEFAULT_MODEL
            up = await asyncio.get_running_loop().run_in_executor(None, adapter.upstream_chat, self.session_key, chat_model, messages, max_tokens, None)
            if up.get("status") != 200:
                err = ((up.get("json") or {}).get("error") or {})
                raise RuntimeError("upstream " + str(up.get("status")) + ": " + str(err.get("message") or "")[:160])
            uj = up["json"]
            reply = (((uj.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
            resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or adapter.DEFAULT_MODEL
            usage_in = uj.get("usage") or {}
            credits = int(up["headers"].get("x-holosol-credits-charged") or 0)
            quote = int(up["headers"].get("x-holoio-price-micro-usd") or 0)
        except Exception as e:
            await self._err("server_error", "response_failed", str(e)[:240])
            rbase2 = dict(rbase); rbase2["status"] = "failed"; rbase2["status_details"] = {"type": "failed", "error": {"type": "server_error", "code": "response_failed", "message": str(e)[:240]}}
            await self.emit("response.done", response=rbase2)
            return
        pcm = b""
        if has_audio:
            try:
                pcm = await asyncio.get_running_loop().run_in_executor(None, _synthesize_pcm16, reply, 24000)
            except Exception:
                pcm = b""
        item = {"id": item_id, "object": "realtime.item", "type": "message", "status": "in_progress", "role": "assistant", "content": []}
        await self.emit("response.output_item.added", response_id=response_id, output_index=0, item=item)
        part_index = 0
        if has_text:
            await self.emit("response.content_part.added", response_id=response_id, item_id=item_id, output_index=0, content_index=part_index, part={"type": "text", "text": ""})
            text_index = part_index; part_index += 1
        else:
            text_index = 0
        if has_audio:
            await self.emit("response.content_part.added", response_id=response_id, item_id=item_id, output_index=0, content_index=part_index, part={"type": "audio", "transcript": ""})
            audio_index = part_index; part_index += 1
        else:
            audio_index = text_index
        words = reply.split(" ")
        for i in range(0, len(words), 6):
            piece = " ".join(words[i:i + 6]) + (" " if i + 6 < len(words) else "")
            if has_text:
                await self.emit("response.output_text.delta", response_id=response_id, item_id=item_id, output_index=0, content_index=text_index, delta=piece)
            await self.emit("response.audio_transcript.delta", response_id=response_id, item_id=item_id, output_index=0, content_index=audio_index, delta=piece)
        if has_audio and pcm:
            for i in range(0, len(pcm), 4800):
                await self.emit("response.audio.delta", response_id=response_id, item_id=item_id, output_index=0, content_index=audio_index, delta=base64.b64encode(pcm[i:i + 4800]).decode())
        await self.emit("response.audio_transcript.done", response_id=response_id, item_id=item_id, output_index=0, content_index=audio_index, transcript=reply)
        if has_text:
            await self.emit("response.output_text.done", response_id=response_id, item_id=item_id, output_index=0, content_index=text_index, text=reply)
        if has_audio:
            await self.emit("response.audio.done", response_id=response_id, item_id=item_id, output_index=0, content_index=audio_index)
        content = []
        if has_text:
            content.append({"type": "text", "text": reply})
            await self.emit("response.content_part.done", response_id=response_id, item_id=item_id, output_index=0, content_index=text_index, part={"type": "text", "text": reply})
        if has_audio:
            content.append({"type": "audio", "transcript": reply})
            await self.emit("response.content_part.done", response_id=response_id, item_id=item_id, output_index=0, content_index=audio_index, part={"type": "audio", "transcript": reply})
        final_item = {"id": item_id, "object": "realtime.item", "type": "message", "status": "completed", "role": "assistant", "content": content}
        await self.emit("response.output_item.done", response_id=response_id, output_index=0, item=final_item)
        self.conversation.append({"item_id": item_id, "role": "assistant", "text": reply, "item": final_item})
        self.previous_item_id = item_id
        usage = {"total_tokens": int(usage_in.get("total_tokens") or 0), "input_tokens": int(usage_in.get("prompt_tokens") or 0),
                 "output_tokens": int(usage_in.get("completion_tokens") or 0),
                 "input_token_details": {"text_tokens": int(usage_in.get("prompt_tokens") or 0), "audio_tokens": 0},
                 "output_token_details": {"text_tokens": int(usage_in.get("completion_tokens") or 0), "audio_tokens": 0}}
        ptxt = reply.encode("utf-8")
        in_sha = adapter.sha256_hex(adapter.canonical_json(messages))
        out_sha = adapter.sha256_hex(ptxt)
        core = {"schema": "holoio/realtime-response/1", "response_id": response_id, "session_id": self.session_id, "model": resolved,
                "transcript": reply, "transcript_sha256": out_sha, "audio_sha256": adapter.sha256_hex(pcm), "audio_bytes": len(pcm),
                "usage": usage, "credits_charged": credits, "quote_micro_usd": quote, "transport": self.transport}
        receipt, _rc = adapter.make_receipt_header(adapter.canonical_json(core), in_sha, out_sha, "openai-realtime", resolved, slot)
        done = dict(rbase)
        done.update({"status": "completed", "output": [final_item], "usage": usage})
        await self.emit("response.done", response=done, holoio_receipt=receipt, holoio_receipt_core=core, credits_charged=credits, quote_micro_usd=quote)


async def realtime_ws(request):
    session_key = _session(request)
    if not session_key:
        return web.json_response({"error": {"message": "Provide Authorization: Bearer hs_... or OpenAI-Beta: realtime=v1 + key", "type": "invalid_request_error", "code": "missing_api_key"}}, status=401)
    ws = web.WebSocketResponse(max_msg_size=16 * 1024 * 1024)
    await ws.prepare(request)
    model = request.query.get("model") or "holoio-realtime-1"
    async def send(obj):
        if not ws.closed:
            await ws.send_json(obj)
    rt = RealtimeSession(send, session_key, model, "websocket")
    await rt.start()
    try:
        async for msg in ws:
            if msg.type == WSMsgType.TEXT:
                try:
                    j = json.loads(msg.data)
                    if not isinstance(j, dict):
                        raise ValueError("object required")
                except Exception as e:
                    await rt._err("invalid_request_error", "invalid_json", str(e)[:160])
                    continue
                await rt.handle(j)
            elif msg.type == WSMsgType.BINARY:
                await rt._err("invalid_request_error", "binary_not_supported", "send JSON events with base64 audio in input_audio_buffer.append")
            elif msg.type == WSMsgType.ERROR:
                break
    except Exception:
        pass
    finally:
        if not ws.closed:
            await ws.close()
    return ws


async def realtime_calls(request):
    session_key = _session(request)
    if not session_key:
        return web.json_response({"error": {"message": "Provide Authorization: Bearer hs_...", "type": "invalid_request_error", "code": "missing_api_key"}}, status=401)
    sdp = None; cfg = {}
    ct = (request.headers.get("Content-Type") or "").lower()
    try:
        if "application/sdp" in ct:
            sdp = (await request.text()).strip()
        elif "multipart/form-data" in ct:
            post = await request.post()
            sdp = str(post.get("sdp") or "").strip()
            if post.get("session"):
                cfg = json.loads(str(post.get("session")))
        elif "application/json" in ct:
            j = await request.json()
            sdp = str(j.get("sdp") or "").strip()
            if isinstance(j.get("session"), dict):
                cfg = j["session"]
        else:
            raw = (await request.text()).strip()
            if raw.startswith("v=0"):
                sdp = raw
    except Exception as e:
        return web.json_response({"error": {"type": "invalid_request_error", "code": "invalid_offer", "message": str(e)[:200]}}, status=400)
    if not sdp or "v=0" not in sdp or "m=" not in sdp:
        return web.json_response({"error": {"type": "invalid_request_error", "code": "invalid_offer", "message": "SDP offer body required (application/sdp, JSON sdp, or multipart)"}}, status=400)
    try:
        from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription
    except Exception as e:
        return web.json_response({"error": {"type": "server_error", "code": "webrtc_unavailable", "message": str(e)[:200]}}, status=503)
    _install_rtc_udp_range()
    model = request.query.get("model") or "holoio-realtime-1"
    pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    cid = "rt_" + uuid.uuid4().hex[:16]
    state = {"pc": pc, "rt": None}
    _RT_PEERS[cid] = state

    def bind_rt(channel, sender):
        rt = RealtimeSession(sender, session_key, model, "webrtc", cfg)
        state["rt"] = rt
        async def on_msg(m):
            try:
                raw = m if isinstance(m, str) else m.decode("utf-8", "replace")
                j = json.loads(raw)
                if not isinstance(j, dict):
                    raise ValueError("object required")
            except Exception as e:
                await rt._err("invalid_request_error", "invalid_json", str(e)[:160]); return
            await rt.handle(j)
        channel.on("message", lambda m: asyncio.ensure_future(on_msg(m)))
        asyncio.ensure_future(rt.start())

    @pc.on("datachannel")
    def on_datachannel(channel):
        async def send(obj):
            if channel.readyState == "open":
                channel.send(json.dumps(obj, separators=(",", ":")))
        bind_rt(channel, send)

    @pc.on("connectionstatechange")
    async def on_conn():
        if pc.connectionState in ("failed", "closed"):
            _RT_PEERS.pop(cid, None)

    try:
        await pc.setRemoteDescription(RTCSessionDescription(sdp=sdp, type="offer"))
        answer = await pc.createAnswer()
        await pc.setLocalDescription(answer)
        if pc.iceGatheringState != "complete":
            ev = asyncio.Event()
            @pc.on("icegatheringstatechange")
            def on_ice():
                if pc.iceGatheringState == "complete":
                    ev.set()
            try:
                await asyncio.wait_for(ev.wait(), timeout=5.0)
            except asyncio.TimeoutError:
                pass
        return web.Response(body=pc.localDescription.sdp, status=200, content_type="application/sdp",
                            headers={"X-Holoio-Adapter": "openai-realtime-webrtc", "X-Holoio-RTC-Id": cid})
    except Exception as e:
        _RT_PEERS.pop(cid, None)
        try: await pc.close()
        except Exception: pass
        return web.json_response({"error": {"type": "invalid_request_error", "code": "sdp_error", "message": str(e)[:200]}}, status=400)


def make_app():
    app = web.Application(client_max_size=16 * 1024 * 1024)
    app.router.add_get("/v1/listen", listen)
    app.router.add_get("/v1/realtime", realtime_ws)
    app.router.add_post("/v1/realtime/calls", realtime_calls)
    app.router.add_post("/v1/text-to-speech/{voice_id}", tts)
    app.router.add_post("/v1/text-to-speech/{voice_id}/stream", tts)
    app.router.add_get("/v1/voices", voices)
    app.router.add_get("/holoio/v1/audio-ws/health", health)
    return app


if __name__ == "__main__":
    web.run_app(make_app(), host=HOST, port=PORT, print=None)
