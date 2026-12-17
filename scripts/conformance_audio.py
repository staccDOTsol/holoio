#!/usr/bin/env python3
"""OpenAI-compatible audio endpoints conformance: /v1/audio/transcriptions, /translations, /speech over faster-whisper + espeak-ng."""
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


def raw(path: str, body: bytes, ct: str, auth: bool = True):
    h = {"User-Agent": "holoio-audio-conformance/1", "Accept": "application/json, audio/wav, audio/mpeg, text/plain"}
    if auth:
        h["Authorization"] = "Bearer " + KEY
    if ct:
        h["Content-Type"] = ct
    req = urllib.request.Request(BASE + path, data=body, method="POST", headers=h)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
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


def multipart(file_bytes: bytes, filename: str = "audio.wav", fields: dict | None = None, ct: str = "audio/wav") -> tuple[bytes, str]:
    bound = "----holoioAudioBoundary987"
    parts = []
    for k, v in (fields or {"model": "whisper-1"}).items():
        parts.append(f"--{bound}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
    parts.append(f"--{bound}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\nContent-Type: {ct}\r\n\r\n".encode() + file_bytes + b"\r\n")
    parts.append(f"--{bound}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={bound}"


def main() -> int:
    ev = {"schema": "holoio/audio-endpoints-conformance/1", "generated_unix": int(time.time()), "checks": {}, "details": {}}
    c = ev["checks"]
    wav_path = pathlib.Path("/tmp/holoio_asr.wav")
    if not wav_path.exists():
        import subprocess
        subprocess.run(["say", "-o", str(wav_path), "--file-format=WAVE", "--data-format=LEI16@16000", "hello world this is a test of the holoio pipeline"], check=False)
    wav_data = wav_path.read_bytes()

    # raw speech wav
    speech_req = {"model": "tts-1", "voice": "alloy", "input": "Hello from HoloIO audio test", "response_format": "wav"}
    st, h, rawb = raw("/v1/audio/speech", json.dumps(speech_req).encode(), "application/json")
    ev["details"]["speech_wav"] = {"status": st, "ct": h.get("content-type"), "bytes": len(rawb), "riff": rawb[:4] == b"RIFF", "receipt": verify(h.get("x-holo-receipt"), rawb)}
    c["speech_wav_ok"] = st == 200 and "audio/wav" in (h.get("content-type") or "") and rawb[:4] == b"RIFF" and len(rawb) > 1000 and verify(h.get("x-holo-receipt"), rawb)
    tts_wav = rawb

    # raw speech mp3
    st, h, mp3 = raw("/v1/audio/speech", json.dumps(dict(speech_req, response_format="mp3")).encode(), "application/json")
    ev["details"]["speech_mp3"] = {"status": st, "ct": h.get("content-type"), "bytes": len(mp3), "receipt": verify(h.get("x-holo-receipt"), mp3)}
    c["speech_mp3_ok"] = st == 200 and "audio/mpeg" in (h.get("content-type") or "") and len(mp3) > 500 and verify(h.get("x-holo-receipt"), mp3)

    # raw transcription
    mp, ct = multipart(wav_data, "asr.wav")
    st, h, rawb = raw("/v1/audio/transcriptions", mp, ct)
    j = json.loads(rawb) if st == 200 else {}
    txt = (j.get("text") or "").lower()
    ev["details"]["transcription_raw"] = {"status": st, "ct": h.get("content-type"), "text": txt[:160], "duration": j.get("duration"), "receipt": verify(h.get("x-holo-receipt"), rawb)}
    c["transcriptions_raw_ok"] = st == 200 and ("hello" in txt or "world" in txt) and "test" in txt and verify(h.get("x-holo-receipt"), rawb)

    # raw translation
    mp2, ct2 = multipart(wav_data, "asr.wav", {"model": "whisper-1"})
    st, h, rawb = raw("/v1/audio/translations", mp2, ct2)
    jt = json.loads(rawb) if st == 200 else {}
    ev["details"]["translation_raw"] = {"status": st, "task": jt.get("task"), "text": (jt.get("text") or "")[:160], "receipt": verify(h.get("x-holo-receipt"), rawb)}
    c["translations_raw_ok"] = st == 200 and jt.get("task") == "translate" and ("hello" in (jt.get("text") or "").lower() or "world" in (jt.get("text") or "").lower()) and verify(h.get("x-holo-receipt"), rawb)

    # text response format
    mp3b, ct3 = multipart(wav_data, "asr.wav", {"model": "whisper-1", "response_format": "text"})
    st, h, rawb = raw("/v1/audio/transcriptions", mp3b, ct3)
    ev["details"]["transcription_text_format"] = {"status": st, "ct": h.get("content-type"), "text": rawb[:120].decode("utf-8", "replace"), "receipt": verify(h.get("x-holo-receipt"), rawb)}
    c["transcriptions_text_format_ok"] = st == 200 and "text/plain" in (h.get("content-type") or "") and "hello" in rawb.decode("utf-8", "replace").lower() and verify(h.get("x-holo-receipt"), rawb)

    # TTS -> STT round trip
    mpr, ctr = multipart(tts_wav, "tts.wav")
    st, h, rawb = raw("/v1/audio/transcriptions", mpr, ctr)
    jr = json.loads(rawb) if st == 200 else {}
    rt = (jr.get("text") or "").lower()
    ev["details"]["tts_stt_roundtrip"] = {"status": st, "text": rt[:160], "receipt": verify(h.get("x-holo-receipt"), rawb)}
    c["tts_to_stt_roundtrip_ok"] = st == 200 and "hello" in rt and verify(h.get("x-holo-receipt"), rawb)

    # official openai SDK paths
    try:
        import openai
        client = openai.OpenAI(api_key=KEY, base_url=BASE + "/v1", timeout=120)
        sp = client.audio.speech.create(model="tts-1", voice="alloy", input="Hello from HoloIO audio test", response_format="wav")
        sbytes = sp.content
        ev["details"]["openai_sdk_speech"] = {"bytes": len(sbytes), "riff": sbytes[:4] == b"RIFF"}
        c["openai_sdk_speech"] = sbytes[:4] == b"RIFF" and len(sbytes) > 1000
        tr = client.audio.transcriptions.create(model="whisper-1", file=("asr.wav", wav_data, "audio/wav"))
        tt = (getattr(tr, "text", "") or getattr(tr, "get", lambda *a: "")("text", "") or "").lower()
        ev["details"]["openai_sdk_transcription"] = {"text": tt[:160]}
        c["openai_sdk_transcriptions"] = bool(tt) and ("hello" in tt or "world" in tt)
        tl = client.audio.translations.create(model="whisper-1", file=("asr.wav", wav_data, "audio/wav"))
        tltext = (getattr(tl, "text", "") or "").lower()
        ev["details"]["openai_sdk_translation"] = {"text": tltext[:160]}
        c["openai_sdk_translations"] = bool(tltext) and ("hello" in tltext or "world" in tltext)
    except Exception as e:
        ev["details"]["openai_sdk_error"] = type(e).__name__ + ": " + str(e)[:300]
        c["openai_sdk_speech"] = False
        c["openai_sdk_transcriptions"] = False
        c["openai_sdk_translations"] = False

    # errors
    e1, _, _ = raw("/v1/audio/speech", json.dumps({"model": "tts-1", "voice": "alloy"}).encode(), "application/json")
    mpb, ctb = multipart(b"", "empty.wav")
    e2, _, _ = raw("/v1/audio/transcriptions", mpb, ctb)
    e3, _, _ = raw("/v1/audio/speech", json.dumps(speech_req).encode(), "application/json", auth=False)
    mp4, ct4 = multipart(wav_data, "asr.wav")
    e4, h4, b4 = raw("/v1/audio/transcriptions", mp4, ct4, auth=False)
    ev["details"]["errors"] = {"speech_missing_input": e1, "transcription_empty": e2, "speech_no_auth": e3, "transcription_no_auth": e4, "e4_body": b4[:200].decode("utf-8", "replace")}
    c["audio_error_shapes"] = e1 == 400 and e2 == 400 and e3 == 401 and e4 == 401

    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "audio_endpoints_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all": ev["all_checks_true"], "passed": sum(1 for v in c.values() if v), "total": len(c)}, indent=2))
    print(json.dumps({k: ev["details"].get(k) for k in ("transcription_raw", "translation_raw", "tts_stt_roundtrip", "openai_sdk_transcription")}, indent=1)[:1000])
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
