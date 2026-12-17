# Audio endpoints (OpenAI-compatible)

Service: holoio-mime.service on lt-1 and chi-1 (Caddy `/v1/audio/*` -> 127.0.0.1:17470), scripts/holoio_mime_server.py.
Evidence: results/audio_endpoints_conformance.json (10/10 checks true), scripts/conformance_audio.py.

- POST /v1/audio/transcriptions: multipart file (+ model, response_format json|text); faster-whisper 1.2.1 tiny.en, greedy beam 1, temperature 0, int8, cpu_threads 1; returns {"text","task","language","duration","model"} or plain text; X-Holo-Receipt hr1 over exact response bytes.
- POST /v1/audio/translations: same pipeline, task translate -> English.
- POST /v1/audio/speech: JSON {"model","voice","input","response_format":"wav"|"mp3"}; espeak-ng generates wav, ffmpeg encodes mp3; returns audio bytes with X-Holo-Receipt hr1 over exact audio bytes.
- Official openai 3.72.0 SDK speech.create, transcriptions.create, translations.create all pass. TTS wav -> STT roundtrip transcribes "Hello from ..." text. Missing keys 401 (request body drained first for upstream keepalive). Missing input/file 400.

Honest limits: English tiny.en ASR model; espeak-ng en-us default voice for TTS; Deepgram-style WebSocket streaming and ElevenLabs-style streaming TTS are not implemented; image generation endpoints remain unimplemented.

## Streaming audio (10/10 conformance)

Service: holoio-audio-ws.service on lt-1 and chi-1 (`scripts/holoio_audio_ws_server.py`, 127.0.0.1:17480, Caddy routes `/v1/listen`, `/v1/text-to-speech/*`, `/v1/voices`, `/holoio/v1/audio-ws/*`). Evidence: results/audio_streaming_conformance.json, scripts/conformance_audio_streaming.py.

- Deepgram-style WebSocket STT: `wss://rpc.holosol.xyz/v1/listen?model=nova-2&language=en` with `Authorization: Token hs_...` or Bearer; binary audio frames -> `SpeechStarted`; text `{"type":"CloseStream"}` -> `Results` JSON with `channel.alternatives[0].transcript`, words, `is_final`, `holoio_receipt` hr1 over canonical result bytes, `transcript_sha256`; then `Metadata` with audio sha256, duration, models, latency. Missing auth returns 401.
- ElevenLabs-style TTS: `POST /v1/text-to-speech/{voice_id}` and `/stream` with `xi-api-key: hs_...` or Bearer; JSON `{"text":"..."}`; espeak-ng + ffmpeg produces chunked `audio/mpeg` (or wav if ffmpeg missing) with `X-Holo-Receipt` over exact full audio bytes; `/v1/voices` lists voice `holoio-espeak-en-us` with hr1 receipt. Streaming mp3 verified by sending back to `/v1/audio/transcriptions` (roundtrip transcript contains hello/world).
- Honest limits: English tiny.en ASR; single espeak-ng en-us voice; Deepgram/ElevenLabs protocol subsets.
