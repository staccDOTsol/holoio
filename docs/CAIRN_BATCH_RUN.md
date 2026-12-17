# 57 unique items through the recursive Cairn run API

## Coalescing

All candidate lists were coalesced into unique items with no maximum: 57 items total in `data/cairn_batch_items.json` (built by `scripts/build_cairn_batch_items.py`).

- Household/finance: 11 (H01-H11)
- Canada/US politics and macro: 8 (P01-P08)
- Solana/Crypto Twitter and audit/Hylo items: 19 (S01-S19)
- @STACCoverflow postulations: 19 (C01-C19)

Merged duplicates:

- A1/B1/D3 -> H01 winter heating
- A2/B2/D1 -> H02 median-home affordability
- A3/B3 -> H03 holiday drive vs fly
- A4/B4 -> H04 weekly grocery basket
- A5/B5 -> H05 EV vs gas annual energy
- A6/B6 -> H06 mortgage payment shock
- A8/B7 -> H07 heat pump/insulation payback
- A7/B9 -> H09 first-year baby costs
- A9/B10 -> H10 holiday dinner vs catering
- C1+C5 -> S01 Solana vs Ethereum throughput/fees/1000 transfers
- F1+F2 -> C01 audits worthless / not a serious industry (Hylo context)
- F12+F13 -> C11 safety statements (same 2024 thread)

All external-world values are candidate-supplied public-style figures or explicit scenario assumptions; each fact states which. Arithmetic and rule checks are verified; external data was not live-fetched.

## Run

Every item was queued via `POST https://rpc.holosol.xyz/cairn/runs` with a 4-step plan and four named growing agents: `intake` (input normalization, one paid call), `analyst` (calculation), `verdict` (verdict), and `synthesizer` (goal completion). The server keeper followed returned `next_calls` recursively until each engine project completed.

Per item:

- Engine project created with title, origin, goal and hints; intents claimed by agent heartbeat and concluded into facts f001-f003; project completed toward goal by `synthesizer`.
- One paid model call made through `aichat.fyi` using the caller's HoloSol prepaid key, charged from the live curve quote (whole credits, half-up from micro-USD), with signed `X-Holo-Receipt` verified by `replay_check` against the stored raw response.
- Three signed `qwg/cairn/1` protocol posts submitted to `/holoio/v1/cairns`: claim and result by the worker key, verify by a distinct verifier key, giving status `verified_unconfirmed`, `canonical=false`.

Batch totals (primary 57 runs):

- 57/57 items completed; 57/57 engine projects completed
- 228 worker agents grown (4 per run)
- 57 paid calls, 224 credits charged, 10,629 micro-USD quoted, credits remaining 19,630
- 56/57 primary receipts verified; 1 primary receipt missing on C07 run_049 due to aichat-edge Solana slot timeout
- 171 protocol posts, 57/57 tasks `verified_unconfirmed`, canonical false

Repair (C07):

- Root cause fixed in `aichat-edge-compat` `__holoFinalizedSlot()`: now retries 3 times (2.2s timeout) and falls back to cached slot, so receipt signing does not drop on a cold-isolate RPC timeout. Deployed to Cloudflare Worker.
- Repair run `run_062` on project `proj_067` completed with 1 paid call: 2 credits charged at 112 micro-USD quote, receipt verified. Totals with repair: 58 paid calls, 57 receipts verified (57/57 items have a verified paid receipt), 226 credits charged, 10,741 micro-USD quoted.

Anchor:

- Protocol store merkle root anchored in a Solana memo transaction via player-1:
  - tx `255yuuYeu57mmej3K8y2nCoQF2y7NrrtPmcD3wP8AEx3dGomHqLKMvntDtmkQ4fqkiUP8meXL6T1VZotnXZkGuHC`
  - slot 482563930
  - root `b531c1ea726ffb96b96870285e5279f8381accfef4fa069a0531575b0804e9fe`
  - posts in store 185 (see `results/cairn_batch/run.json` for full values)

## Space

`https://huggingface.co/spaces/staccs/cairn-batch-001` (raw `https://staccs-cairn-batch-001.static.hf.space/`)

Same layout as the condo run Space: current HEAD at top (no references to previous states), immutable snapshots of old HEAD states at the bottom, newest first. 60 states committed: queued, 57 item states, batch anchor, C07 repair. 59 old states at bottom.

Live per-item content in HEAD: item title and answer, four KPIs, origin/goal and derived facts, growing agent table, paid-call billing and verified receipt, recursive run proof (run id, project id, head sha256, protocol task hash/posts/status, reviewer keys), verification/data-status caveat, and the returned `next_calls`.

## Evidence files

- `data/cairn_batch_items.json` - 57 coalesced items with facts, intents, verifiers, checks
- `results/cairn_batch/run.json` - full batch results, charges, protocol posts, anchor, honest limits
- `results/cairn_batch/repair.json` - C07 repair evidence
- `results/cairn_batch/progress.json` - resumable progress/history state
- `results/cairn_batch/index.html`, `hf_cards/cairn-batch-001/` - Space source
- `results/cairn_run_api_test.json` - API live test (all true)
- `docs/CAIRN_RUN_API.md` - run API documentation
