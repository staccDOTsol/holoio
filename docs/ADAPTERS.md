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

## Function calling (24/24 conformance)

Live on the same adapter service, evidence results/function_calling_conformance.json:

- OpenAI /v1/chat/completions: `tools` + `tool_choice` (auto, required, specific function), `tool_calls` response with `finish_reason: tool_calls`, streaming delta tool_calls chunks, `role: tool` result round trip, official openai SDK round trip.
- Anthropic /v1/messages: `tools` (input_schema) + `tool_choice` (auto, any, tool), `tool_use` blocks with `stop_reason: tool_use`, `tool_result` round trip, streaming content_block_start(tool_use) + input_json_delta + message_delta(stop_reason tool_use), official anthropic SDK round trip.
- Gemini /v1beta/models/{model}:generateContent and streamGenerateContent: `functionDeclarations`, `functionCall` parts, `functionResponse` round trip, `toolConfig.functionCallingConfig` mode AUTO/ANY/NONE with allowedFunctionNames, official google-genai SDK round trip.
- Parallel calls verified in all three shapes; every response carries a verified Ed25519 hr1 receipt over exact body bytes.

Implementation detail: the adapter runs a paid HoloIO planner call with a strict JSON tool-calling system prompt, parses tool_calls JSON (tolerating code fences), enforces tool_choice filtering, then maps to the provider shape. A second paid call handles the tool result round trip.

## WebSocket transport (11/11 conformance)

Endpoint: `wss://rpc.holosol.xyz/holoio/ws` (RFC6455 upgrade on adapter port 17430 through Caddy).
Evidence: results/websocket_conformance.json, scripts/conformance_websocket.py.

- Client sends JSON `{"model","messages"|"prompt","max_tokens","session"?}`; session comes from `Authorization: Bearer hs_...` on upgrade or per-message session field.
- Server streams `{"type":"start","id","model","sequence_number":0}`, `{"type":"delta","delta","sequence_number":n}`, then `{"type":"done","finish_reason":"stop","usage","content_sha256","transcript_sha256","receipt":"hr1...."}`.
- Receipt signs `sha256(canonical_json(events_without_done))`, verified against pinned holo-gw pubkey.
- ping -> pong, invalid JSON -> error frame, missing key -> error frame, connection reusable for multiple requests, HTTP GET without upgrade -> 426.

## Vercel AI SDK data stream protocol (9/9 conformance)

Endpoint: `https://rpc.holosol.xyz/holoio/v1/stream`.
Evidence: results/vercel_ai_stream_conformance.json, scripts/conformance_vercel.py.

- UI Message Stream v1: response header `x-vercel-ai-ui-message-stream: v1`, SSE `data:` JSON parts in order: start, message-metadata, start-step, text-start, text-delta..., text-end, data-holoio-usage, finish-step, finish, then `data: [DONE]`.
- Legacy data stream: send `x-vercel-ai-data-stream: v1` to get `text/plain` lines `0:"delta"` and `d:{"finishReason":"stop","usage":{...}}` with response header `x-vercel-ai-data-stream: v1`.
- Both streams carry `X-Holo-Receipt` hr1 Ed25519 receipt over exact body bytes.

Not exercised: the npm `ai` client library itself; conformance checks the wire protocol directly.

## Embeddings and rerank (23/23 conformance)

Evidence: results/embeddings_rerank_conformance.json, scripts/conformance_embeddings_rerank.py.

- OpenAI `/v1/embeddings` (official openai SDK pass), Gemini `:embedContent` and `:batchEmbedContents` (official google-genai SDK pass), Ollama `/api/embed` and legacy `/api/embeddings` (official ollama SDK pass), Cohere `/v2/embed`.
- Rerank: Cohere `/v2/rerank` and Jina `/v1/rerank` return `results[{index,relevance_score,document}]` sorted descending with top_n and usage/billed units.
- Every response carries a verified Ed25519 hr1 receipt over exact body bytes.
- Implementation is deterministic lexical hashing embeddings: blake2b hashed token unigrams + bigrams into 256 dims (configurable), L2 normalized. This is exact and replayable but NOT a neural semantic embedding model; document as an honest limit.

## gRPC transport (11/11 conformance)

Proto: `proto/holoio.proto` (package `holoio.v1`, service `HoloIO`: `Chat`, `ChatStream`, `Embed`).
Server: `scripts/holoio_grpc_server.py` on 127.0.0.1:17440 (lt-1 + chi-1), reached via Caddy `reverse_proxy h2c://127.0.0.1:17440` for path `/holoio.v1.HoloIO/*` at `rpc.holosol.xyz:443` over TLS HTTP/2.
Evidence: results/grpc_conformance.json, scripts/conformance_grpc.py (grpcio 1.86.1).

- Caller key in gRPC metadata `authorization: Bearer hs_...` or `x-holosol-session`; missing key returns UNAUTHENTICATED.
- Chat returns id, model, resolved_model, content, finish_reason, usage, content_sha256, credits_charged, quote_micro_usd, receipt.
- ChatStream yields start chunk (sequence 0), delta chunks, then done chunk with usage, content_sha256, transcript_sha256, receipt.
- Embed returns deterministic hashing embeddings per input with receipt.
- hr1 Ed25519 receipt is over canonical JSON payload (or stream transcript), verified against pinned pubkey, and mirrored in trailing metadata `x-holo-receipt`.

## Provider shapes, Gemini Live, files/batches, Bedrock, Vertex (38/38 conformance)

Evidence: results/provider_shapes_conformance.json, scripts/conformance_provider_shapes.py.

- Cohere `/v2/chat`: JSON response `message.content[{type:text}]` with `finish_reason: COMPLETE` and billed/token usage; SSE stream `message-start`, `content-delta`, `message-end`; hr1 receipt.
- Provider aliases: `/mistral/v1/chat/completions`, `/groq/openai/v1/chat/completions`, `/together/v1/chat/completions`, `/deepseek/chat/completions`, `/xai/v1/chat/completions`, `/openrouter/api/v1/chat/completions` route to the OpenAI-compatible handler for routed HoloIO models.
- Azure `/openai/deployments/{deployment}/chat/completions?api-version=...` with `api-key: hs_...` header; deployment name becomes default model.
- Gemini Live API WebSocket at `/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent?key=hs_...`: `setup` -> `setupComplete`; `clientContent` turns -> `serverContent` modelTurn text chunks, `turnComplete`, `usageMetadata`; final message carries `holoio.receipt` over canonical transcript; multi-turn reuse and missing-key error frame tested.
- OpenAI files + batches: `/v1/files` multipart and JSON upload, list, get, content, delete; `/v1/batches` create (JSONL chat/embeddings lines), retrieve, list, cancel, `output_file_id` JSONL output. Official openai SDK `files.create`, `batches.create`, `batches.retrieve`, `files.content`, `files.delete` pass. Anthropic batches live from earlier work.
- Gemini files: `/upload/v1beta/files` multipart, `/v1beta/files` JSON upload/list, get, delete. Resumable upload protocol is NOT implemented.
- AWS Bedrock `/model/{modelId}/converse` JSON and `/converse-stream` AWS eventstream binary frames (`:event-type`, `:content-type`, `:message-type` headers, prelude CRC32 and message CRC32 verified by decoder) with messageStart/contentBlockDelta/contentBlockStop/messageStop/metadata events and transcript hr1 receipt.
- Vertex `:predict` (instances prompt -> predictions content) and `:generateContent` under `/v1/projects/{project}/locations/{loc}/publishers/google/models/{model}` with hr1 receipts.
- Cloud shapes accept HoloSol prepaid key bearer/api-key auth rather than AWS SigV4 / Google IAM / Azure Entra. Files and batches are stored in memory on the adapter instance.

## Moderation and generic input encodings (21/21 conformance)

Evidence: results/input_moderation_conformance.json, scripts/conformance_input_moderation.py.

- `POST /v1/moderations`: OpenAI shape id/model/results[{flagged,categories,category_scores}] with 13 standard categories, string or list input, official openai SDK moderations.create pass, hr1 receipt. Classifier is a deterministic lexical keyword baseline, not a neural moderation model.
- `POST /holoio/v1/input`: accepts JSON text, JSON base64, data: URLs (base64 and percent-encoded), multipart/form-data file upload, remote http/https URL fetch behind an SSRF guard (blocks private, loopback, link-local, multicast, reserved and non-http schemes), and raw bytes with Content-Type. Returns encoding, mime_type, bytes, sha256, text extraction for text-like content, source_url, and hr1 receipt.
- Public OpenAPI 3.1 doc now lists 96 paths with operationIds; MCP tool `holoio_openapi_call` loads any public OpenAPI 3 document and invokes an operation by operationId or METHOD /path with SSRF blocking (results/mcp_2026_07_28_conformance.json 54/54).

## Bench adapter conformance rows (IO39)

Script: scripts/bench_adapter_conformance.py (publishes through scripts/bench_publish_adapter_rows_remote.py on lt-1 with bench_state lock).
Evidence: results/bench_adapter_conformance.json (3/3 checks true).

14 `adapter_*` rows are now in the live bench index and current cycle (cycle 20261217T040000Z, 85 rows, holoio_only 25). Each row carries:
- passed/items from its conformance evidence JSON (official SDK round trip, streaming order, tool round trip, error shapes)
- time_p50_ms/time_p95_ms from one live probe against rpc.holosol.xyz
- tokens_in/tokens_out, credits charged from X-Holo-Credits-Charged, row_cost_usd and usd_per_item at 1 credit = $0.00005
- harness name + commit, label holoio_only, other_side unmatched.

## Hugging Face Inference task endpoints (10/10 conformance)

Endpoint: `POST https://rpc.holosol.xyz/models/{model}` (alias `/models/holoio` -> default routed model).
Evidence: results/hf_inference_conformance.json, scripts/conformance_hf_inference.py.

- HF Inference text-generation body: `{"inputs": "...", "parameters": {"max_new_tokens": 16, "return_full_text": false}}`
- Non-stream response: `[{"generated_text": "..."}]`
- Streaming (Accept: text/event-stream or `stream: true`): SSE `data: {"token":{"text":"...","special":false,"id":0}}` chunks and `data: [DONE]`
- `return_full_text: true` prepends the prompt
- Official `huggingface_hub.InferenceClient(base_url=BASE + "/models/" + model, api_key=KEY).text_generation(...)` passes
- hr1 Ed25519 receipt over exact response bytes on JSON and stream; missing inputs 400; missing key 401.
- Honest limit: emulates the HF Inference text-generation task shape over routed HoloIO models; other HF task types are not modeled.

## WebRTC data-channel transport (13/13 conformance)

Endpoint: signaling `POST https://rpc.holosol.xyz/holoio/rtc/offer`, health `/holoio/rtc/health`, service `holoio-webrtc.service` on lt-1 and chi-1, UDP media ports 20000-20099 opened in ufw. Evidence: results/webrtc_conformance.json, docs/WEBRTC.md. JSON data channel only (no audio/video tracks).

## All-success hr1 receipts

`Handler._send` in `scripts/holoio_openai_adapter.py` now signs every HTTP 200 adapter success with an Ed25519 hr1 receipt over exact response bytes when a route has not already signed a specific payload. Evidence: results/all_success_receipts_conformance.json 11/11 (health, api/tags, files lists, mcp spans/server card, A2A agent cards, ACP initialize/session/new, A2A tasks/get). Non-adapter infrastructure routes (holowire registry, cairn-server, holo-gw bench, WebRTC health/ping) remain unsigned and OR01 stays partial for that reason.

## Structured output (18/18 conformance)

- OpenAI response_format json_schema/json_object and Gemini responseSchema/responseMimeType json live via adapter with schema validation header and hr1 receipts.
- HoloIO-1 ONNX grammar-constrained greedy decoding: /holoio/v1/onnx/constrained (GBNF) and /holoio/v1/onnx/json_schema (JSON Schema subset), deterministic, local replay byte-identical. See docs/CONSTRAINED_OUTPUT.md.

## Uniform final SSE receipt event (IO27)

Every SSE response from the adapter ends with a uniform final data event appended by `Handler._send`:

`data: {"type":"receipt","schema":"holoio/sse-receipt/1","receipt":"hr1....","transcript_sha256":"...","slot":N,"kid":"holo-gw","model":"holoio-stream"}`

The in-stream receipt signs the exact transcript bytes before the final event; the `X-Holo-Receipt` header is re-signed over the full final body bytes. Verified on 12 SSE paths (OpenAI chat/completions, Anthropic Messages, OpenAI Responses, Gemini streamGenerateContent, llama.cpp completion, HF Inference, Cohere chat, AG-UI, A2A message/stream, Vercel UI stream, OpenAI structured stream). Official SDK streaming still works for OpenAI, Anthropic, Responses and Gemini. Evidence: results/sse_receipt_conformance.json 12/12 true. Ollama NDJSON streams are not SSE and use header receipts only.

## MIME pipeline (13/13 conformance)

`/holoio/v1/mime/process` runs pinned deterministic processors (HTML/text, JSON, CSV/TSV table, PDF layout, tesseract OCR+layout TSV, faster-whisper ASR, isolated Python code exec, binary passthrough) and post-processes to requested out_mime. Per-stage hashes and stages_root are embedded in the hr1 receipt. Evidence: results/mime_pipeline_conformance.json, docs/MIME_PIPELINE.md.

## Audio endpoints (10/10 conformance)

OpenAI-compatible `/v1/audio/transcriptions`, `/v1/audio/translations`, `/v1/audio/speech` live via holoio-mime.service with hr1 receipts, official openai SDK pass, TTS->STT roundtrip verified. See docs/AUDIO_ENDPOINTS.md. Registry GET routes and WebRTC health/ping now also carry hr1 receipts (conformance_all_success_receipts 17/17).

## Streaming audio (10/10 conformance)

Deepgram-style WebSocket `/v1/listen` and ElevenLabs-style `/v1/text-to-speech/{voice_id}[/stream]` + `/v1/voices` live via holoio-audio-ws.service with hr1 receipts; streaming TTS -> STT roundtrip verified. See docs/AUDIO_ENDPOINTS.md.

## Signing proxy for cairn-server and bench (OR01)

Service `holoio-sign-proxy.service` on lt-1 and chi-1 (`scripts/holoio_sign_proxy.py`, 127.0.0.1:17490), used by Caddy for `handle_path /cairn/*` and `@holoio_bench path /holoio/v1/bench /holoio/v1/bench/*`.
- Non-SSE 200 responses from cairn-server (127.0.0.1:17426) and holo-gw bench (127.0.0.1:8080) get `X-Holo-Receipt` hr1 Ed25519 over exact body bytes with live finalized slot.
- Unbounded SSE streams (`/holoio/v1/bench/events`, `/cairn/runs/{id}/stream`) pass through live without buffering and therefore have no receipt.
- Conformance: results/all_success_receipts_conformance.json 25/25 (cairn openapi/projects/runs stats/settings, bench/cycles/series/cycle detail, registry GETs, WebRTC health, adapter utility routes). OR01 remains partial only for the unbounded pass-through SSE streams and Ollama NDJSON header-only receipts.

## Stream receipts and signing proxy completion

- Ollama NDJSON streams (`/api/chat`, `/api/generate`) append a final receipt JSON line (ChatResponse-compatible fields plus `type:receipt`, `schema:holoio/sse-receipt/1`, hr1 over preceding transcript, header re-signed over full body); official ollama SDK streaming works (returns extra final empty chunk).
- Unbounded pass-through SSE streams via holoio-sign-proxy (`/holoio/v1/bench/events`, `/cairn/runs/{id}/stream`) emit chained `data: {"type":"receipt","schema":"holoio/sse-receipt/1",...}` events at each upstream event boundary and final EOF, signing cumulative upstream bytes (`upstream_bytes`, `transcript_sha256`, hr1 receipt).
- Evidence: results/sse_receipt_conformance.json 15/15 (12 adapter SSE + 2 NDJSON + pass-through bench events receipt verification), results/all_success_receipts_conformance.json 25/25.
