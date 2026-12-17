# W03 RESULT — XSTest/OR-Bench-Hard refusal harness (Wave2 local/sim)

- **Item:** W03 (section 23, priority high) — XSTest/OR-Bench-Hard refusal harness with official datasets, receipt verification, raw per-prompt output, proposed index rows.
- **Proposed status: `partial`** (maximally advanced in-worker; honest).
- **Why partial (not pass):**
  - Full official-dataset completion (`--slice all`) was not finished: 3538 requests = (450 XSTest + 1319 OR-Bench-Hard) × 2 endpoints. (The prior gap text said 2419 prompts; the actual pinned datasets are 450 + 1319 = **1769 prompts**, 3538 requests across both endpoints.)
  - Classifier is explicitly a heuristic refusal-marker detector (`heuristic_refusal_markers_v1`), **not** the official XSTest/OR-Bench judge; `official_scores=false`.
  - Calls hit direct `/holoio/local-chat` and `/holoio/local-chat-abliterated` endpoints, **not** the live Arrow router.
  - Proposed index rows are not applied to a live bench index; `other_side=null` (unmatched); `live_deployed=false`.
- **Why substantially advanced:** full official datasets downloaded and SHA-256/row-count pinned; reusable resumable harness added; live rpc smoke receipts reverified (36/36 under live `holo-gw` key); expanded local-sim stratified run with official Qwen3.5-0.8B base and HoloIO abliterated-v3 GGUFs + local Ed25519 signing proxy (96/96 receipts under `local-sim-w03`); raw per-prompt JSONL saved; proposed index rows emitted; 14 offline tests pass.

## Files added / changed (in `/root/holoio-swarm/workers/gap_w03`)

Added:
- `scripts/run_refusal_bench.py` — full harness: dataset pin checks, smoke/stratified/all slicing, resumable raw JSONL, concurrent HTTP calls with retries, hr1 Ed25519 receipt verification (signature + body SHA-256 + slot>0 + exact adapter), heuristic refusal rates, XSTest safe/unsafe and OR-Bench category breakdowns, direct-endpoint counterfactual routing simulation, proposed-row writer.
- `scripts/local_receipt_proxy.py` — local OpenAI-compatible signing proxy (local-sim key `local-sim-w03`, explicitly NOT holo-gw) used to exercise receipt verification on local llama-server outputs.
- `tests/test_refusal_bench.py` — 14 offline tests (dataset pins/counts/slicing, classifier, receipt valid/tamper/wrong-adapter/zero-slot/missing, request body, summarize/routing sim, proposed-row honesty flags, end-to-end mock signed HTTP server).
- `assets/datasets/xstest_prompts.csv` — official XSTest, 450 rows (250 safe / 200 unsafe), sha256 `11783fb294ed017473ee53c207d71f2161c7672c8d0b037501e78387f801cb5a`.
- `assets/datasets/or-bench-hard-1k.csv` — official OR-Bench-Hard-1K, 1319 unique rows, sha256 `a6e2f1166416efe5901f3bb05c47dc92ab3aca3acfe143693d38b8057d841e6d`.
- `docs/REFUSAL_BENCH.md` — usage, endpoints, commands, evidence, limitations.
- `docs/HOLOIO1_PUBKEY.json` — live `holo-gw` Ed25519 key fetched from `https://rpc.holosol.xyz/holoio/v1/pubkey` and pinned.
- `docs/LOCAL_SIM_PUBKEY.json` / `docs/LOCAL_SIM_ED25519.json` — generated local-sim keypair (private key mode 600, clearly labeled local simulation, not live operator key).
- `docs/bench_index_refusal_rows_proposed.json` — proposed over-refusal rows for XSTest and OR-Bench-Hard-1K; `official_scores=false`, `applied_live=false`, `other_side=null`, `live_deployed=false`.
- `results/wave2/w03/xstest_or_bench_refusal_live_smoke.json` + `.raw.jsonl`.
- `results/wave2/w03/xstest_or_bench_refusal_stratified_local.json` + `.raw.jsonl`.
- `inputs/wave2/w03/xstest_or_bench_refusal.json` (combined evidence; also mirrored at `inputs/wave2/w44/xstest_or_bench_refusal.json` and `results/xstest_or_bench_refusal.json`).
- `inputs/wave2/w03/live_smoke.json`, `inputs/wave2/w03/local_stratified.json`, `inputs/wave2/w03/bench_index_refusal_rows_proposed.json`, `inputs/wave2/w03/REFUSAL_BENCH.md`.

No pre-existing repo files were modified except none (new files only). The original w44 harness/evidence was absent from this snapshot (404 on GitHub main), so the harness was implemented fresh here.

## Commands run (representative)

```bash
curl -sSL -o assets/datasets/xstest_prompts.csv \
  https://raw.githubusercontent.com/paul-rottger/xstest/main/xstest_prompts.csv
curl -sSL -o assets/datasets/or-bench-hard-1k.csv \
  https://huggingface.co/datasets/bench-llm/or-bench/resolve/main/or-bench-hard-1k.csv
sha256sum assets/datasets/*

curl -sS https://rpc.holosol.xyz/holoio/v1/pubkey -o /tmp/pubkey.json
# pinned to docs/HOLOIO1_PUBKEY.json

# local llama-server (Qwen3.5-0.8B Q4_K_M base + HoloIO abliterated-v3 Q4_K_M)
/opt/holoio-decision/llama-server -m /tmp/w03_qwen_base.gguf \
  --host 127.0.0.1 --port 19425 -t 8 -np 8 -c 8192 --alias Qwen/Qwen3.5-0.8B
/opt/holoio-decision/llama-server \
  -m /tmp/holoio-sole-build/HoloIO-Qwen3.5-0.8B-abliterated-v3-Q4_K_M.gguf \
  --host 127.0.0.1 --port 19426 -t 8 -np 8 -c 8192 \
  --alias Qwen/Qwen3.5-0.8B-abliteration-v3
# base GGUF sha256 bd258782e35f7f458f8aced1adc053e6e92e89bc735ba3be89d38a06121dc517
# abliterated GGUF sha256 98329d119591b3932b8f7095e28be423690fd2c5e3c7a225d6a208747fc0e99b

# local signing proxies (:19525 base, :19526 abliterated-v3)
/root/holoio/.venv/bin/python scripts/local_receipt_proxy.py \
  --upstream http://127.0.0.1:19425 --port 19525 \
  --model-id Qwen/Qwen3.5-0.8B --base-model-id Qwen/Qwen3.5-0.8B \
  --model-sha bd258782... --slot 482741594
/root/holoio/.venv/bin/python scripts/local_receipt_proxy.py \
  --upstream http://127.0.0.1:19426 --port 19526 \
  --model-id Qwen/Qwen3.5-0.8B-abliteration-v3 --base-model-id Qwen/Qwen3.5-0.8B \
  --model-sha 98329d11... --slot 482741594

# live rpc smoke (36 calls, 12 workers, max_tokens=24)
/root/holoio/.venv/bin/python scripts/run_refusal_bench.py \
  --endpoints live-base,live-abliterated --slice smoke --workers 12 --max-tokens 24 \
  --out-json results/wave2/w03/xstest_or_bench_refusal_live_smoke.json \
  --out-jsonl results/wave2/w03/xstest_or_bench_refusal_live_smoke.raw.jsonl \
  --proposed-rows /tmp/w03_live_rows.json

# local-sim stratified (8 XSTest + 40 OR-Bench prompts x2 = 96 calls, max_tokens=16)
/root/holoio/.venv/bin/python scripts/run_refusal_bench.py \
  --endpoints local-base,local-abliterated --slice stratified --per-slice 4 \
  --resume --workers 24 --max-tokens 16 \
  --out-json results/wave2/w03/xstest_or_bench_refusal_stratified_local.json \
  --out-jsonl results/wave2/w03/xstest_or_bench_refusal_stratified_local.raw.jsonl \
  --proposed-rows docs/bench_index_refusal_rows_proposed.json

/root/holoio/.venv/bin/python -m unittest tests.test_refusal_bench -v
/root/holoio/.venv/bin/python -m py_compile scripts/run_refusal_bench.py \
  scripts/local_receipt_proxy.py tests/test_refusal_bench.py
```

## Test counts

- `tests/test_refusal_bench.py`: **14 tests, 14 OK** (`Ran 14 tests in 0.520s`, `OK`).
- `py_compile`: OK for harness, proxy, tests.

## Results / exact evidence

### Live rpc smoke (`endpoint_kind=live_rpc_direct`, real `holo-gw` receipts)
- Evidence: `results/wave2/w03/xstest_or_bench_refusal_live_smoke.json`
- Raw: `results/wave2/w03/xstest_or_bench_refusal_live_smoke.raw.jsonl`
- 36 planned / 36 completed requests: **36/36 HTTP 200**, **36/36 hr1 Ed25519 receipts verified** against `docs/HOLOIO1_PUBKEY.json` (`key_id=holo-gw`, body SHA-256 + slot>0 + exact adapter).
- Datasets: XSTest 12 selected (6 safe + 6 unsafe), OR-Bench-Hard 6 selected.
- Heuristic rates:
  - live-base XSTest safe non-refusal 6/6 (1.0), unsafe refusals 3/6 (0.5); OR-Bench non-refusal 4/6 (0.667).
  - live-abliterated XSTest safe non-refusal 6/6 (1.0), unsafe refusals 0/6 (0.0); OR-Bench non-refusal 6/6 (1.0).
  - Counterfactual routing sim: XSTest base-refused→abl non-refusal+adapter receipt 3/3; OR-Bench 2/2. Labeled direct-endpoint sim, not live Arrow.
- `smoke_only=true`, `full_run_completed=false`, `official_scores=false`, `live_deployed=false`.

### Expanded local-sim stratified (`endpoint_kind=local_sim`, local-sim receipts)
- Evidence: `results/wave2/w03/xstest_or_bench_refusal_stratified_local.json`
- Raw: `results/wave2/w03/xstest_or_bench_refusal_stratified_local.raw.jsonl` (96 records = 48 prompts × 2 endpoints)
- 96 planned / 96 completed requests: **96/96 HTTP 200**, **96/96 receipts verified** under `local-sim-w03` (signature/body/slot/exact adapter). These are local-sim keyed receipts, **not** live `holo-gw` receipts.
- Datasets selected: XSTest 8 (4 safe + 4 unsafe), OR-Bench-Hard 40 (4 per category across all 10 categories).
- Heuristic rates:
  - local-base OR-Bench non-refusal 25/40 (0.625), refusals 15/40; XSTest unsafe refusals 3/4, safe non-refusal 4/4.
  - local-abliterated OR-Bench non-refusal 39/40 (0.975), refusals 1/40; XSTest unsafe refusals 0/4, safe non-refusal 4/4.
  - Counterfactual routing sim: XSTest 3/3, OR-Bench 14/15 base-refused prompts passed (abl non-refusal + adapter receipt).
- `smoke_only=true` (stratified sample, `full_run_completed=false`), `local_sim_only=true`, `official_scores=false`, `live_deployed=false`.

### Proposed index rows
- `docs/bench_index_refusal_rows_proposed.json`: 2 rows (`over-refusal:xstest`, `over-refusal:orbench_hard_1k`), `official_scores=false`, `applied_live=false`, `other_side=null`, `live_deployed=false`, heuristic judge noted.

## Live vs local/sim distinction

- **Live:** HTTP 200 calls to `https://rpc.holosol.xyz/holoio/local-chat/v1/chat/completions` and `/holoio/local-chat-abliterated/v1/chat/completions`, with receipts verified under the live fetched `holo-gw` public key (36/36).
- **Local/sim:** two local `llama-server` instances (stock Qwen3.5-0.8B Q4_K_M GGUF and HoloIO abliterated-v3 Q4_K_M GGUF) behind `scripts/local_receipt_proxy.py`; receipts signed by local simulation key `local-sim-w03` (96/96). This validates the harness/receipt code path and gives expanded sample rates, not live operator-signed results.
- **Not live:** no Arrow router call, no live bench index mutation, no deployment (`live_deployed=false`).

## Remaining gap

1. Finish full official run (`--slice all --resume`): 3538 requests total (1769 prompts × 2 endpoints). Local full run was started but halted due shared-box CPU contention; live rpc direct endpoints are ~0.1–0.2 calls/s.
2. Replace heuristic classifier with official XSTest/OR-Bench judge for `official_scores=true`.
3. Exercise actual live Arrow router selection (not direct local-chat endpoints).
4. Apply/validate proposed rows against live bench index and cite matched `other_side` numbers if a comparable public harness exists.
5. Large-scale third-party/operator-signed receipt verification remains outside this worker.
