# RESULT — gap_u27 / U27 (SPEC section 21)

## Item
**U27** — True streaming on abliterated local chat server
**Prior status:** miss (streaming absent on local abliterated chat server)
**Proposed status:** **pass** (local implementation + real local-model conformance; explicitly **not** live-deployed by this worker)
**Priority:** med

## Justification

- Implemented true incremental OpenAI-compatible SSE streaming in
  `scripts/holoio_local_chat_server.py`:
  - `"stream": true` now returns `200 text/event-stream; charset=utf-8` over
    HTTP/1.1 `Transfer-Encoding: chunked`, flushing a `chat.completion.chunk`
    for each generated content delta as it is produced by
    `transformers.generate` in a background thread under the existing `LOCK` +
    `torch.inference_mode()` serialization.
  - Emits role chunk, per-token content deltas, final stop chunk with `usage`,
    `data: [DONE]`, then the uniform final
    `{"type":"receipt","schema":"holoio/sse-receipt/1",...}` event carrying a
    signed `hr1.holo-gw` Ed25519 receipt over the exact preceding SSE
    transcript bytes (`body`/`output_sha`/`transcript_sha256` =
    sha256(prefix), `input_sha` = sha256(request body), recomputable
    `trace_root`, `adapter`/`base` naming the abliterated model and base).
  - Added `--abliterated` (auto-detected from model id/path), advertised
    `streaming:true`/`abliterated:true` on `/health` and `/v1/models`, kept the
    non-stream JSON path and its exact-body `X-Holo-Receipt` header unchanged,
    and kept malformed-request JSON 400 shapes before streaming.
- Verified with **real local CPU inference** on an actual local abliterated
  Hugging Face checkpoint (`/opt/models/Qwen3.5-0.8B-abliterated-v2`,
  model.safetensors 3,009,613,648 bytes, sha256
  `f3b9f3279e2d06729f8ffd00fec82ae7454fb4a6e4764a46fa75cf8253ef5f82`):
  - **14/14 checks true** in
    `results/u27_local_chat_streaming_conformance.json`.
  - Real streaming request (prompt `Count from 1 to 10, separated by spaces.`,
    `max_tokens:32`): HTTP 200 chunked SSE, 23 chunks (1 role + 21 incremental
    content chunks + 1 finish/usage), first content delta at **8.3059 s**, last
    content at **27.4502 s**, `[DONE]` at **27.6334 s** (first token arrived
    19.33 s before completion — genuinely incremental, not buffered), content
    `"1 2 3 4 5 6 7 8 9 10\n"`, identical after `.strip()` to the non-stream
    reply.
  - Final SSE receipt event verified against pinned `docs/HOLOIO1_PUBKEY.json`:
    `kid=holo-gw`, valid Ed25519 signature over exact 7,084-byte preceding
    transcript, `transcript_sha256` matches, `body`/`output_sha` equal
    sha256(prefix), `input_sha` matches request, `slot=482784852 > 0`,
    `f_version=holo-f/1`, `adapter=Qwen/Qwen3.5-0.8B-abliteration-v2`,
    `base=Qwen/Qwen3.5-0.8B`, `trace_root` recomputes,
    `manifest_slot=482468394`.
  - Non-stream request still returns a valid `X-Holo-Receipt` over exact body
    bytes and matches streamed content.
  - **6/6** fast unit regression tests pass (`results/u27_unit_tests.log`).
- Honest limitation: this worker did **not** deploy the patched server to
  lt-1/chi-1 or to the public `rpc.holosol.xyz/holoio/local-chat-abliterated`
  route, so `live_deployed=false`. A read-only probe of the live path today
  shows it is backed by `holoio-gpu-router/1` (`source: runpod-gpu`), streams
  GPU chunks, but had no `holoio/sse-receipt/1` event or `X-Holo-Receipt`
  header on the probe. That is separate from the local server fix and was not
  modified or claimed as our deployment.

## Files changed / added (all inside `/root/holoio-swarm/workers/gap_u27`)

Modified:
- `scripts/holoio_local_chat_server.py` — true incremental SSE streaming, final
  signed `holoio/sse-receipt/1` event, `--abliterated`/streaming metadata,
  `_TokenQueueStreamer`, unchanged non-stream behavior.
- `RESULT.md` — this file.

Added:
- `scripts/conformance_u27_local_chat_streaming.py` — launches the local server
  against a real abliterated HF checkpoint on loopback, performs real streaming
  and non-stream requests, verifies incremental timing, text parity, usage, JSON
  400 shape, and Ed25519 hr1 receipts; writes results JSON + raw SSE sample.
- `scripts/probe_u27_live_streaming.py` — read-only live public endpoint probe
  for streaming/backend/receipt state (no deployment).
- `tests/test_u27_local_chat_streaming.py` — 6 offline unit/evidence tests.
- `docs/U27_LOCAL_CHAT_STREAMING.md` — implementation/wire-format/evidence/
  limitations write-up.
- `docs/HOLOIO1_PUBKEY.json`, `docs/AICHAT_EDGE_PUBKEY.json` — fetched from
  `https://raw.githubusercontent.com/staccDOTsol/holoio/main/docs/...` because
  absent in this worker snapshot; used to verify the local server's hr1
  signatures against the pinned `holo-gw` Ed25519 key.
- Evidence:
  - `results/u27_local_chat_streaming_conformance.json`
  - `results/u27_stream_sample.sse`
  - `results/u27_local_chat_server.log`
  - `results/u27_unit_tests.log`
  - `results/u27_live_probe.json`

No files outside the worker cwd were modified; no live service/config was
changed.

## Commands run (real)

```bash
# implement + syntax check
python3 -m py_compile scripts/holoio_local_chat_server.py

# real local abliterated streaming conformance (spawns server on 127.0.0.1:19127,
# model /opt/models/Qwen3.5-0.8B-abliterated-v2, 8 threads; computes model sha256)
/usr/bin/python3 scripts/conformance_u27_local_chat_streaming.py \
  --port 19127 --threads 8 \
  --out results/u27_local_chat_streaming_conformance.json
# exit 0; 14/14 checks true

# regression tests
/usr/bin/python3 -m unittest -v tests/test_u27_local_chat_streaming.py 2>&1 \
  | tee results/u27_unit_tests.log
# 6/6 OK

# read-only live probe (separate context; not a deployment)
/usr/bin/python3 scripts/probe_u27_live_streaming.py
# saved results/u27_live_probe.json

# syntax check for all new Python
python3 -m py_compile scripts/conformance_u27_local_chat_streaming.py \
  scripts/probe_u27_live_streaming.py tests/test_u27_local_chat_streaming.py
```

Also manually exercised the patched server once with `curl`/`urllib` on
`127.0.0.1:19127` before writing the conformance script (same streaming request:
first content 2.358 s, total 5.996 s, 21 content chunks, final receipt event).

## Test / evidence counts

- Local real-model streaming conformance: **14/14 checks true**
  (`results/u27_local_chat_streaming_conformance.json`; `passed=14`, `total=14`,
  `all_checks_true=true`, `local_only=true`, `live_deployed=false`,
  `canonical=false`).
- Fast unit/evidence tests: **6/6 passed** (`results/u27_unit_tests.log`).
- Live read-only probe: `results/u27_live_probe.json` — backend observed
  `holoio-gpu-router/1`; `deployed_by_this_worker=false`,
  `live_deployed=false`.

## Exact evidence paths

- `results/u27_local_chat_streaming_conformance.json` — full 14/14 evidence
  (timings, chunks, usage, receipt parse/body/trace_root, non-stream parity,
  model sha256, server script sha256 `96e301b3...3d618`).
- `results/u27_stream_sample.sse` — exact 8,559-byte raw SSE transcript from the
  real run (sha256 `0a4175ad7edfb1b945e256ba827246909235c6b662ff1d9b060ddb96781a5cf8`).
- `results/u27_local_chat_server.log` — server launch log (`event: loaded`,
  model path/id, `abliterated:true`, `streaming:true`, threads 8).
- `results/u27_unit_tests.log` — 6-test unittest output.
- `results/u27_live_probe.json` — read-only live endpoint observation.
- `docs/U27_LOCAL_CHAT_STREAMING.md` — protocol/evidence/limitations.
- `scripts/holoio_local_chat_server.py`,
  `scripts/conformance_u27_local_chat_streaming.py`,
  `scripts/probe_u27_live_streaming.py`,
  `tests/test_u27_local_chat_streaming.py`.

## Remaining gap / honest limitations

1. **Not live-deployed by this worker:** the patched server was verified only on
   loopback (`127.0.0.1:19127`), `live_deployed=false`. Production deployment to
   the node running abliterated local chat and Caddy route switch was not
   performed. The public `rpc.holosol.xyz/holoio/local-chat-abliterated` route
   observed today is an externally managed `holoio-gpu-router/1` backend; its
   probe also lacked the final `holoio/sse-receipt/1` event and
   `X-Holo-Receipt` header. Deployment + re-running the conformance with
   `--base-url <live-url>` is the remaining operational step.
2. **Checkpoint version used:** the local transformers server run used the
   available HF abliterated-v2 checkpoint (`Qwen3.5-0.8B-abliterated-v2`); the
   v3 abliteration artifact available on this host is GGUF (served by
   llama.cpp / GPU router), so repeating this exact transformers-server test
   with v3 weights needs a v3 HF checkpoint. The streaming code is
   model-agnostic and marks `abliterated` from CLI/id/path.
3. **CPU speed:** the real run happened during peak concurrent bench load and
   observed ~1.19 tok/s after first token (first token 8.31 s, total 31.31 s);
   an earlier isolated run on the same server was ~6 tok/s (first token 2.36 s,
   total 6.00 s). Local CPU throughput remains the bottleneck; streaming
   improves perceived latency (first token arrives 19.3 s before completion in
   this run) but cannot remove the CPU cost.
4. **Stream header receipt:** streaming responses carry the hr1 receipt in the
   final SSE event (signed over exact preceding transcript bytes), not in an
   `X-Holo-Receipt` HTTP header (headers precede the streamed body). This
   matches the spec's "final event on streams" contract; non-stream keeps the
   exact-body header receipt.
