# Audio endpoints (OpenAI-compatible)

Service: holoio-mime.service on lt-1 and chi-1 (Caddy `/v1/audio/*` -> 127.0.0.1:17470), scripts/holoio_mime_server.py.
Evidence: results/audio_endpoints_conformance.json (10/10 checks true), scripts/conformance_audio.py.

- POST /v1/audio/transcriptions: multipart file (+ model, response_format json|text); faster-whisper 1.2.1 tiny.en, greedy beam 1, temperature 0, int8, cpu_threads 1; returns {"text","task","language","duration","model"} or plain text; X-Holo-Receipt hr1 over exact response bytes.
- POST /v1/audio/translations: same pipeline, task translate -> English.
- POST /v1/audio/speech: JSON {"model","voice","input","response_format":"wav"|"mp3"}; espeak-ng generates wav, ffmpeg encodes mp3; returns audio bytes with X-Holo-Receipt hr1 over exact audio bytes.
- Official openai 3.72.0 SDK speech.create, transcriptions.create, translations.create all pass. TTS wav -> STT roundtrip transcribes "Hello from ..." text. Missing keys 401 (request body drained first for upstream keepalive). Missing input/file 400.

Honest limits: English tiny.en ASR model; espeak-ng en-us default voice for TTS; Deepgram-style WebSocket streaming and ElevenLabs-style streaming TTS are not implemented; image generation endpoints remain unimplemented.
