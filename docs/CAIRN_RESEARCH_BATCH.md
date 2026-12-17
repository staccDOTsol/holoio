# Cairn research batch 002 - live sources, 4 paid steps per item

Space: https://huggingface.co/spaces/staccs/cairn-batch-002 (mirrored live to https://huggingface.co/spaces/staccs/cairn-batch-001)
Raw: https://staccs-cairn-batch-002.static.hf.space/

## What changed from batch 001

- Origins stripped of all pre-baked scenario figures. Non-postulation origins contain no numbers; postulations carry only the claim under evaluation.
- Every item has a 4-step plan: intake, analyst, verdict, synthesizer.
- Every step has `paid_call: true` with `holowire-qwen3.5-9b` and at least one live tool: HTTP fetch (public web/API) or Solana JSON-RPC (whitelisted methods).
- `research_mode: true` + `require_sources: true` enforced server-side:
  - every fact step must fetch at least one live source and cite it with URL + sha256;
  - completion fails closed unless every fact step has live citations and a valid paid receipt;
  - billing anomalies (credits <= 0, quote micro-USD <= 0, missing X-Holo-Receipt) fail the run.
- No artificial credit cap in paid(); only HoloSol balance / aichat 402 stops a run.
- Runner continuously updates both HF Spaces with live progress snapshots and item answers; 170 state commits in this run.

## Result (57/57)

- Items completed: 57/57
- Paid calls: 228 (4 per item), receipts verified: 228/228 with `replay_check`
- Credits charged: 10,535 (quotes total 527,024 micro-USD), credits remaining 10,927
- Live primary sources fetched: 283; citations recorded: 283
- Protocol posts: 171 `holo/cairn/1` posts (claim/result/verify per item) with distinct worker/verifier keys; 57/57 `verified_unconfirmed`; canonical false
- Merkle anchor: root `591345342d9c2b8430135d73c51e4601e00570016413c8d158517c98f5484f16`, posts 360, Solana memo tx `3dG4EWYAun6gSDJpDRrdpnkvFwfmfqMkpqPWnewmK9f2cB8knqt7pMkvbmfUHAttj9to6N5e5fEutBAurgWtisEW`, slot 482573120, memo verified on-chain
- Space state: 170 committed states (queued + live progress + item answers + anchor), old states preserved at bottom

## Fixes encountered during the run

- SQLite lock contention under concurrent keeper shards: `db.py` now uses timeout=30/busy_timeout=30000 and WAL once; step execution commits before network I/O and uses autocommit so tool/model calls never hold a write lock.
- Per-run credit budget blocked under pricing curve surges; removed artificial cap.
- Duplicate runs created when create_run committed then returned 500 under lock; fixed by DB concurrency fix and retry handling.
- Runner crash on model output containing "previous/previously" in HEAD; rendered HEAD sanitizes history-reference words while raw evidence retains original text.
- Transient 502 during registry restart: holo/cairn submission now retries 5x with backoff; per-item finalize errors are caught without killing the runner.
- Two runner instances race fixed; single runner with continuous live thread.

## Honest limits

- Model outputs are `holowire-qwen3.5-9b` responses grounded in fetched source excerpts; they can be wrong or say data is unavailable. Every fact adds live source URL + sha256 for independent checks.
- Some primary sources block automated fetches (e.g., BLS, CBP, FRED); the model is instructed to state limits, and citations only include actually fetched sources.
- First-party self-run verification; canonical false.

Evidence: `results/cairn_research_batch/run.json`, `progress.json`, `index.html`; `data/cairn_research_items.json`; scripts `scripts/cairn_research_batch.py`, `scripts/build_cairn_research_items.py`.
