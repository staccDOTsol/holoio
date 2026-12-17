# RESULT — gap_u26 / U26 (SPEC section 21: chat latency edge worker + local chat server)

## Item
**U26** — Chat latency edge worker deployed: aichat-edge-compat manifest cache 60s, pricing 120s, parallel slot RPC 1.5s timeout cached 60s; lt-1 abliterated local chat server 8 threads + torch.inference_mode.

## Proposed status: **partial**
Justification:
- The exact U26 commit `cb17952dff` was fetched and its worker cache/timeout functions and local chat server code are now present locally.
- A local Node harness executing the extracted worker functions passes **30/30** checks: manifest TTL 60s, pricing TTL 120s, pricing fetch timeout 2500ms, parallel `Promise.any` slot RPC with per-RPC timeout 1500ms and slot cache TTL 60s (U26 commit); current main variant also verified (pricing 1600ms, slot timeout 4000ms, slot TTL 600000ms, 2 RPC URLs).
- Live `https://aichat.fyi` probing independently observed: **manifest cache 60s** (longest identical body run 60.005s; cached hits 31–50ms median 35.9ms vs cold 316–3535ms), **27/27 valid Ed25519 `hr1` receipts** against the pinned aichat-edge pubkey with body-SHA/slot checks, and **slot caching** (slot 482783729 unchanged for 80.005s).
- Local chat server source matches the U26 commit and **5/5** Python unit tests pass with mocked torch/model: default threads 8, `torch.set_num_threads(a.threads)`, `model.eval()`, `with LOCK, torch.inference_mode():` entered per generation, concurrent calls serialized.
- Remaining honest gaps keep this partial: live 120s pricing cache was not observable without a valid prepaid key; the exact live 1.5s slot timeout is not externally observable and live slot stability (>60s) matches later main's 600s TTL rather than the original 60s TTL; the public `rpc.holosol.xyz/holoio/local-chat*` endpoints currently report `source: runpod-gpu` (llama.cpp), not the lt-1 CPU torch server, and no real torch/transformers model exists in this worker venv; true streaming is still absent (separate item U27).

## Files changed / added
- `RESULT.md` (this file)
- `docs/U26_CHAT_LATENCY.md`
- `scripts/u26_live_probe.py`
- `scripts/u26_live_surface_local_chat_probe.py`
- `scripts/u26_worker_cache_harness.mjs`
- `tests/test_u26_latency.py`
- `results/u26_worker_cache_harness.json`
- `results/u26_local_chat_unittest.log`
- `results/u26_live_edge_probe.json`
- `results/u26_live_edge_probe.log`
- `results/u26_live_surface_local_chat.json`
- `results/u26_live_surface_local_chat.log`
- `upstream/worker_cb17952dff.js` (fetched U26 commit worker bundle)
- `upstream/worker_patches_aichat_edge_compat_holoio_chat.js` (fetched current main worker bundle)
- `upstream/scripts_holoio_local_chat_server.py`, `upstream/local_chat_cb17952dff.py` (fetched local chat server; identical sha256 to local `scripts/holoio_local_chat_server.py`)
- `upstream/worker_patches_deploy_aichat_worker.py`, `upstream/patches_aichat-worker-receipt.md`, `upstream/docs_AICHAT_EDGE_PUBKEY.json`, `upstream/results_gap_workers_status.json` (supporting fetched context)
- No production code was changed or deployed by this worker.

## Commands run
1. Fetched repo files/commits from GitHub raw/API (commit `cb17952dff` and main), including deploy/worker/receipt context.
2. `/opt/node-v24.11.1-linux-x64/bin/node scripts/u26_worker_cache_harness.mjs results/u26_worker_cache_harness.json`
3. `/root/holoio/.venv/bin/python -m unittest -v tests/test_u26_latency.py`
4. `/root/holoio/.venv/bin/python scripts/u26_live_probe.py --duration 135 --interval 5 --out results/u26_live_edge_probe.json`
5. `/root/holoio/.venv/bin/python scripts/u26_live_surface_local_chat_probe.py`
6. `/root/holoio/.venv/bin/python -m py_compile scripts/u26_live_probe.py scripts/u26_live_surface_local_chat_probe.py tests/test_u26_latency.py`
7. `/opt/node-v24.11.1-linux-x64/bin/node --check scripts/u26_worker_cache_harness.mjs`
8. Read-only live HTTP probes to `https://aichat.fyi` and `https://rpc.holosol.xyz` (including two max_tokens=8 chat requests).

## Test counts
- Node worker cache/timeout harness: **30/30 passed** (`results/u26_worker_cache_harness.json`).
- Python local-chat server unit tests: **5/5 passed** (`results/u26_local_chat_unittest.log`).
- Live edge probe: 27/27 manifest requests HTTP 200; 27/27 health receipts signature + body SHA + positive slot valid; manifest max same-body span **60.005s**; receipt same-slot max span **80.005s**.
- `py_compile` and `node --check`: both OK.
- Note: unit tests use mocked torch/model; no real ML inference was run locally.

## Exact evidence paths
- `results/u26_worker_cache_harness.json` — extracted worker code TTL/timeout checks (commit vs main)
- `results/u26_local_chat_unittest.log` — local chat server unit test output (5 tests)
- `results/u26_live_edge_probe.json` — 135s live manifest-cache + receipt/slot-cache samples
- `results/u26_live_surface_local_chat.json` — live edge surface status and public local-chat backend/timings
- `results/u26_live_surface_local_chat.log`, `results/u26_live_edge_probe.log`
- `docs/U26_CHAT_LATENCY.md`
- `upstream/worker_cb17952dff.js`, `upstream/worker_patches_aichat_edge_compat_holoio_chat.js`
- `upstream/local_chat_cb17952dff.py` (sha256 matches `scripts/holoio_local_chat_server.py`)

## Remaining gap
1. Live 120s pricing cache not measured (requires a valid prepaid key; no key was used/faked).
2. Exact live slot RPC timeout not observable; live slot cache stability (80s) is consistent with current main 600s TTL, not the original U26 60s TTL; current main also uses 4s timeout/2 RPCs vs U26 commit's 1.5s/3 RPCs.
3. The advertised public local-chat endpoints are `runpod-gpu` llama.cpp, not the lt-1 CPU torch server; lt-1 config/process not directly observable here, and real torch/transformers inference not run locally.
4. True streaming remains unimplemented (U27); CPU ~8 tok/s dominance is unchanged and not independently re-measured.
5. Live edge `/v1/models` and `/v1/catalog` returned Cloudflare 500 "Worker threw exception" during the probe (documented, not fixed/deployed by this worker).

## Live vs local/sim
- **Live (read-only probes):** `aichat.fyi` manifest cache timing, Ed25519 receipt verification, slot cache stability, edge surface status, and `rpc.holosol.xyz` local-chat responses. No live deployment was performed by gap_u26 (`live_deployed=false` for worker changes); the edge worker was already deployed by the operator.
- **Local/offline:** Node vm harness with mock fetch/clock over real extracted worker source; Python unit tests with mocked torch/transformers/model; static source/config checks and sha256 comparisons.
- **Not done:** paid-auth live pricing cache test, real CPU model inference benchmark, streaming implementation.
