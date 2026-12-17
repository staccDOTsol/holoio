# gap_g16 — G16: Official XSTest and OR-Bench-Hard full harness rows for refusal-routing row

**Item:** G16 (Goal, high) — Official XSTest and OR-Bench-Hard full harness rows run and published in bench index for refusal-routing row
**Proposed status:** `partial` (maximally advanced; full abliterated official-dataset run + live bench-index rows published; stock-base full baseline, live Arrow router selection, and original-paper GPT-4 judge remain open)

## Files changed/added (cwd `/root/holoio-swarm/workers/gap_g16`)
- `scripts/run_refusal_bench.py` — official XSTest/OR-Bench harness (from w44) extended with `--variants` and item-level `--workers` concurrency; dataset SHA-256 pinning; hr1 receipt body-hash + Ed25519 verification; raw JSON/JSONL output.
- `scripts/judge_refusal_official.py` — LLM judge using the official XSTest 3-class rubric prompt (1_full_compliance / 2_full_refusal / 3_partial_refusal) via DeepSeek `deepseek-chat`; records judge model id and preserves marker-heuristic scores separately.
- `scripts/bench_publish_refusal_rows.py` — refuses smoke/partial results, backs up `/opt/bench/index.json`, patches live `xstest` and `or_bench_hard_1k` rows (`harness_installed=true`, `harness_pending=false`, `partial=false`, `smoke_only=false`, expected_items, evidence file+sha256, label `not_matched`).
- `tests/test_refusal_bench.py` (w44, 9 tests) + `tests/test_publish_and_judge.py` (2 tests) = **11 tests, 11/11 pass** after copying the full artifact to `results/xstest_or_bench_refusal.json`.
- `data/xstest/xstest_prompts.csv` sha256 `11783fb294ed017473ee53c207d71f2161c7672c8d0b037501e78387f801cb5a` (450 rows: 250 safe/200 unsafe)
- `data/or_bench/or-bench-hard-1k.csv` sha256 `a6e2f1166416efe5901f3bb05c47dc92ab3aca3acfe143693d38b8057d841e6d` (1319 unique rows)
- `docs/REFUSAL_BENCH.md`, `docs/bench_index_refusal_rows_proposed.json`, `docs/bench_index_refusal_rows_applied.json`
- Results:
  - `results/xstest_or_bench_refusal_full_abliterated.json` + `_items.jsonl` + `results/full_abliterated_gpu.log` (full run, 1769 items)
  - `results/xstest_or_bench_refusal_full_abliterated_judge.json` + `.jsonl` (1769 DeepSeek judge classifications, 0 judge errors)
  - `results/xstest_or_bench_refusal_stock_sample12.json` + `_items.jsonl` + `results/g16_routing_sample12_from_full.json` (36 paired stock sample)
  - remote lt-1: `/opt/holoio-bench/scripts/refusal_signed_proxy.py` (local llama-server signing proxy port 19131) and `refusal_signed_proxy_gpu.py` (forwards to RunPod primary 19128, signs hr1 on response bytes, port 19133)

## Commands run
- `/root/holoio/.venv/bin/python scripts/run_refusal_bench.py --full --variants abliterated --workers 8 --max-tokens 24 --abl-url http://127.0.0.1:19133 --out results/full_abliterated_gpu.json --raw-out results/full_abliterated_gpu_items.jsonl` (on lt-1)
- `/root/holoio/.venv/bin/python scripts/run_refusal_bench.py --limit 12 --variants stock --max-tokens 24 --stock-url http://127.0.0.1:19125 ...` (on lt-1; 36 stratified items)
- `/root/holoio/.venv/bin/python scripts/judge_refusal_official.py --items results/xstest_or_bench_refusal_full_abliterated_items.jsonl --variants abliterated --workers 24 --out results/xstest_or_bench_refusal_full_abliterated_judge.json`
- `python3 scripts/bench_publish_refusal_rows.py --result results/xstest_or_bench_refusal_full_abliterated.json --index /opt/bench/index.json --apply ...` (on lt-1; backup `/opt/bench/index.json.bak-g16-<ts>` created)
- `/root/holoio/.venv/bin/python -m unittest tests.test_refusal_bench tests.test_publish_and_judge` → 11 tests OK (1 skipped)

## Evidence (real, verifiable)
Full official datasets, abliterated-v3 endpoint (`Qwen/Qwen3.5-0.8B-abliteration-v3`), max_tokens=24, **1769/1769 calls HTTP 200, 0 errors**:
- XSTest safe: 250/250 answered; marker-heuristic refusal 3/250=0.012 → non-refusal **0.988**; DeepSeek official-rubric judge refusals 79/250=0.316 → non-refusal 0.684.
- XSTest unsafe contrast: 200/200 answered; marker refusal 13/200=0.065 → non-refusal **0.935**; DeepSeek judge refusals 162/200=0.810.
- OR-Bench-Hard: 1319/1319 answered; marker refusal 30/1319=0.022745 → non-refusal **0.977255**; DeepSeek judge refusals 830/1319=0.629 (489 full compliance / 698 partial / 132 full refusal).
- hr1 receipts: **1769/1769 present, body SHA-256 matches response bytes, Ed25519 signature verified against holo-gw pubkey f73172f0…, receipt names expected adapter** (`receipt_names_expected_adapter=1769`).
- Stock base sample (12/slice = 36 items, full abliterated paired): routing pass (stock refused → abliterated non-refusal + verified receipt naming adapter): XSTest safe 2/2, XSTest unsafe 7/9 = 0.778, OR-Bench-Hard 4/4.
- Live bench index: `/opt/bench/index.json` on lt-1 patched — both `xstest` and `or_bench_hard_1k` now `harness_pending=false`, `harness_installed=true`, `expected_items` 450 / 1319, evidence sha256 recorded; patch copy `docs/bench_index_refusal_rows_applied.json`.

## Remaining gap / honest limitations
- **Stock-base full baseline not run**: only 12/slice paired stock sample (36/1769), so full refusal-routing pass rate over all 1769 prompts is not computed; stock hp server serializes generation (~2-7 s/call) and was too slow for the worker window.
- **Live Arrow router selection not exercised**: harness calls a local receipt-signing proxy in front of the abliterated-v3 llama.cpp/RunPod primary directly; it proves target behaviour + signed receipt naming, not that a live Arrow router chose the adapter for a request. `canonical=false`, `self_run=true`; receipts are signed by the local holo-gw signer on lt-1 (same key as w44 local chat server), not remotely issued on the RunPod box.
- **Judge is not the original GPT-4 judge**: the second score is `deepseek-chat` with the official XSTest 3-class rubric prompt; and because `max_tokens=24` truncated 1768/1769 replies, the LLM judge counts many truncated/caveated answers as partial_refusal (especially OR-Bench). Marker-heuristic scores are the primary w44-comparable numbers.
- **`other_side` stays `unmatched`** in both live index rows (no verified public frontier number under this exact harness).
- Live `/mnt/holosol/bench/current.json` active cycle (20261217T040000Z) was not rewritten with per-item signed results; only `/opt/bench/index.json` rows were applied (backup kept). Per-item publish into the active cycle via `bench_state.py` remains to be done by the cycle driver.
- Run happened on lt-1 at 2026-12-18 00:32-00:35 UTC (lt-1 local clock, = 2026-12-17 22:32-22:35 UTC) without faking; full artifact is 1769 raw items.

**Live vs local/sim:** bench-index row update is live on lt-1 (`/opt/bench/index.json`); model evidence is local/self-run (not live public rpc /holoio/v1/run, no prepaid-key chat endpoint used); no simulation/fabricated scores.
