# gap_g01 — RESULT (G01 frontier scoreboard)

## Item
- **G01** | section Goal | priority high
- Title: Frontier scoreboard: per-task-family routed swarm vs named frontier model, same public items fresh seed same scorer, both published.

## Proposed status: `miss` (real local harness added; no completed frontier family measured or won; live endpoint unreachable)

Justification:
- I did **not** complete a full public-item routed-swarm run or publish a real frontier family scoreboard row. The current evidence/gap therefore still holds: **0 families measured, 0 won**, and the live `/holoio/v1/bench` endpoint was unreachable from this box during the worker window (`rpc.holosol.xyz` resolves to `84.32.151.122`, TCP 443/22 timed out repeatedly). No live publish was claimed.
- I added a real, reproducible frontier-scoreboard harness (`scripts/frontier_scoreboard.py`) with strict citation/apples-to-apples validation and a real local GPQA-Diamond execution path (198 public items from `gpqa_diamond.csv`, pinned local Qwen3.5-0.8B abliterated GGUF server, same scorer regex, fresh permutation seed). Its unit tests pass 10/10.
- A full 198-item GPQA-Diamond local run was started against the pinned local model server but did **not finish** in the worker time budget (long GPQA prompts on CPU; background run killed). No partial outputs were written or claimed as a result. Sample real inference calls were observed (llama-server returned real completions and the regex scorer extracted letters), but this is not a completed family measure.
- Blockers: (1) CPU time budget to finish all public items with the 0.8B model server; (2) live bench endpoint/lt-1 unreachable, so no live `/holoio/v1/bench` outside cell could be published; (3) strict apples-to-apples frontier settings for GPT-4o simple-evals (10 repeats, 2048 max tokens, API chat system message) are CPU-infeasible here; (4) no listed/trained specialist exists to actually beat a frontier score on a family.

## Files added/changed
- Added `scripts/frontier_scoreboard.py` — frontier row schema, citation validation, apples-to-apples checks (same items/scorer/harness commit/settings), local llama.cpp `/completion` runner with per-item outputs/latency/tokens/cost, live endpoint attempt (GET, honest timeout), JSON/JSONL/MD output writer. Frontier citation embedded: `gpt-4o-2024-08-06` GPQA 53.1 from `openai/simple-evals` README `6ead091ad8e120d82d08ca67b7dbe9cc4629987d` + `gpqa_eval.py` commit `5e623c2b400af62a1278e23595f95b0853d7fe8a`, settings 0-shot / temp 0 / max_tokens 2048 / n_repeats 10 / regex scorer / 198 items, dataset `gpqa_diamond.csv`.
- Added `tests/test_frontier_scoreboard.py` — 10 unit tests (citation required fields, unmatched not scored, item count/scorer/harness mismatch break apples-to-apples, deviations keep row provisional and never passed, pass only when apples-to-apples and swarm > frontier, prompt/scorer sanity, pinned frontier metadata).
- No changes to live services or live bench state.

## Commands actually run
```bash
# live bench reachability checks (from chi-1, 2026-12-17 ~21:21-21:22 UTC)
curl -sS --max-time 25 https://rpc.holosol.xyz/holoio/v1/bench
# -> curl (28) Connection timed out; DNS -> 84.32.151.122; TCP 443/22 closed/timeout
ssh -i /root/.ssh/bench_lt1 -o ConnectTimeout=8 root@84.32.151.122 'hostname; ...'
# -> ssh: connect to host 84.32.151.122 port 22: Connection timed out
# local chi-1 holo-gw check:
curl http://127.0.0.1:8080/holoio/v1/bench -> 404 {"error":"not found"}
curl 'http://127.0.0.1:8080/holoio/v1/run?task=echo&src=68656c6c6f' -> 200 real HoloIO-1 receipt

# real public data + pinned local model server
curl -sS https://openaipublic.blob.core.windows.net/simple-evals/gpqa_diamond.csv -> /tmp/gpqa_csv (198 rows verified)
curl -sS -L .../mradermacher/Qwen3.5-0.8B-abliterated-GGUF/.../Qwen3.5-0.8B-abliterated.Q4_K_M.gguf -> /tmp/gguf/qwen.gguf
sha256sum /tmp/gguf/qwen.gguf -> 9d1fb8d52e9be4e3c59188a38c14ff2d3d5e0a5790ac26207fbf9eda815a1be9 (matches SPEC userland pin)
/opt/holoio-decision/llama-server -m /tmp/gguf/qwen.gguf --host 127.0.0.1 --port 17499 -c 4096 -b 1024 -ub 1024 -t 12
# real local inference: /completion returned actual completions; sample scorer extracted letters; ~0.5s for 16 tokens / short prompts, but long GPQA prompts made full 198-item run exceed the worker window

# tests
/root/holoio/.venv/bin/python -m unittest tests.test_frontier_scoreboard -v
# Ran 10 tests in 0.008s — OK

# full local run attempted
/usr/bin/python3 scripts/frontier_scoreboard.py --run-local --csv /tmp/gpqa_csv --server http://127.0.0.1:17499 --seed 20261217 --max-tokens 16 --workers 4   # timed out at tool limit, no artifacts written
/usr/bin/python3 scripts/frontier_scoreboard.py --run-local --csv /tmp/gpqa_csv --server http://127.0.0.1:17499 --seed 20261217 --max-tokens 12 --workers 1   # timed out, killed
/usr/bin/python3 scripts/frontier_scoreboard.py --run-local --csv /tmp/gpqa_csv --server http://127.0.0.1:17499 --seed 20261217 --max-tokens 6 --workers 1    # backgrounded, killed before completion; no results file written
```

## Test counts
- `tests/test_frontier_scoreboard.py`: **10/10 pass** (`Ran 10 tests in 0.008s — OK`).
- No completed live/public frontier benchmark run; no full 198-item GPQA result artifact exists. **Do not count this as a measured family.**

## Exact evidence paths
- `scripts/frontier_scoreboard.py`
- `tests/test_frontier_scoreboard.py`
- `RESULT.md`
- (No `results/frontier_scoreboard.json` / `docs/FRONTIER_SCOREBOARD.md` because the local run did not complete; not fabricated.)

## Remaining gap / blockers
- Need an actual completed run of a public benchmark family on the same public items with the published frontier harness/settings/scorer and a fresh seed, with per-item signed results and both sides published; then update `/holoio/v1/bench` outside cell (currently outside=0). Live rpc/lt-1 is currently unreachable from chi-1 (timeout on 84.32.151.122:443/22), and full official harness settings (e.g., simple-evals GPQA 10 repeats × 2048 tokens) are CPU-infeasible on 0.8B without a faster box/GPU; no trained/listed specialist exists yet to win a family honestly.
- Live vs local/sim: **local only**, no live deployment, no live_deployed=true, no completed live bench row, no simulated/fake scores.
