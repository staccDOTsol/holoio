# HoloIO protocol adapters (OpenAI, Anthropic, Gemini, Ollama, llama.cpp)

Service: `holoio-openai-adapter.service` (`scripts/holoio_openai_adapter.py`) on lt-1 and chi-1, port 17430, behind Caddy on `https://rpc.holosol.xyz`.

All adapters forward to the routed aichat.fyi swarm with the caller's HoloSol prepaid key and sign the exact response bytes with the node's Ed25519 key (`holo-gw`, pinned in Solana memo `4PQxcE6w...`), emitting `X-Holo-Receipt: hr1.holo-gw.<b64url receipt>.<b64url ed25519 sig>`.

Implemented and conformance-tested:
- OpenAI Chat Completions `/v1/chat/completions` JSON + SSE, legacy `/v1/completions` JSON + SSE, `/v1/models` via registry. Official openai 3.72.0 SDK chat, streaming chat, completions, models.list pass. Evidence `results/openai_adapter_conformance.json` 10/10.
- Anthropic Messages `/v1/messages` JSON + full SSE event set (message_start, content_block_start, ping, content_block_delta, content_block_stop, message_delta, message_stop), `/v1/messages/count_tokens`, `/v1/messages/batches` create/list/retrieve/results. Official anthropic 2.22.0 SDK messages.create, stream, count_tokens, batches pass. Evidence `results/anthropic_adapter_conformance.json` 8/8.
- Google Gemini `/v1beta/models/{model}:generateContent`, `:streamGenerateContent?alt=sse`, `:countTokens` with `key` query or `x-goog-api-key`. Official google-genai 3.11.1 SDK generate_content, stream, count_tokens pass.
- Ollama `/api/chat`, `/api/generate` (JSON + NDJSON streams), `/api/tags`. Official ollama SDK chat, generate, list pass.
- llama.cpp native `/completion` (JSON + SSE) plus OpenAI-compatible shapes. Evidence `results/gemini_ollama_adapter_conformance.json` 19/19 checks true.

Not implemented: `/api/embed`, OpenAI Responses `/v1/responses`, Realtime/WebRTC/WebSocket, gRPC, NDJSON general SSE receipt final events, function calling, MIME pipeline.
