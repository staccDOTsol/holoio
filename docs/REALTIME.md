# OpenAI Realtime sessions (WebSocket + WebRTC)

Live on both nodes behind Caddy:

- WebSocket: `wss://rpc.holosol.xyz/v1/realtime?model=<model>` (`Authorization: Bearer hs_...`)
- WebRTC: `POST https://rpc.holosol.xyz/v1/realtime/calls?model=<model>` with `Content-Type: application/sdp` offer body (also JSON/multipart `sdp` accepted), returns `application/sdp` answer; events travel on the `oai-events` data channel.

Protocol events supported:
- Server `session.created` / client `session.update` -> `session.updated`
- `input_audio_buffer.append` (base64 PCM16 mono 24kHz) -> `input_audio_buffer.speech_started`, `speech_stopped`, `committed`
- `conversation.item.created`, `conversation.item.input_audio_transcription.completed` (faster-whisper tiny.en)
- `response.create` -> `response.created`, `response.output_item.added`, `response.content_part.added`, `response.output_text.delta`, `response.audio_transcript.delta`, `response.audio.delta` (base64 PCM16 via espeak-ng), `response.audio.done`, `response.output_item.done`, `response.done` with `holoio_receipt` / `holoio_receipt_core`
- `conversation.item.create` / `delete`, `input_audio_buffer.clear`, `response.cancel`
- Invalid JSON/events emit `error` (`invalid_request_error`); missing auth returns 401 on both transports.

Default response model: `HOLOIO_REALTIME_MODEL=Qwen/Qwen3.5-0.8B` (free local CPU model) with fallback to first discovered NVIDIA router model when unset. Set per-session via `?model=` or `session.update`.

Evidence: `results/realtime_conformance.json` 12/12 true (WS + WebRTC, transcript, text+audio deltas, final receipt verified, error events, missing-auth 401).
