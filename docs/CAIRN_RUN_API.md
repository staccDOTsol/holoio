# Cairn recursive persistent run API

Live under `https://rpc.holosol.xyz/cairn/runs` (same FastAPI process as the Cairn fact-graph server on lt-1; `cairn-keeper.service` runs on lt-1 and drives queued runs).

## What it does

`POST /cairn/runs` creates a Cairn project plus a persistent run record and returns immediately with the next API calls to make. A server-side keeper follows the `next_calls` returned by each response recursively until the project status is `completed` (or the run blocks on payment/budget). Every response is itself a set of API calls: `next_calls` contains the exact method, URL and headers for the continuation, plus progress/state/stream endpoints.

Callers pay per paid model step. The caller supplies their HoloSol prepaid key in `X-Holosol-Session` on `POST /runs`; the keeper uses that key on `aichat.fyi` for each paid step, so HoloSol ChatBilling debits the caller's credits from the live scoped curve quote and records paid obligations. The key is stored server-side for the run and never returned in responses. Each charge records credits charged, quote micro-USD, receipt sha256, and the raw aichat response so the signed `X-Holo-Receipt` can be replayed with `swarm.real_receipt.replay_check`.

Workers are dynamic. A run starts with no agents and grows a roster as plan steps name agents (or in auto mode, `worker-1`, `worker-2`, ... up to `max_agents`). Each agent claims its intent via heartbeat, concludes it into a new fact, and moves to idle/released; `agent_count` and `active_agents` are exposed.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| POST | `/cairn/runs` | Create project + persistent run. Body: `title`, `origin`, `goal`, `hints`, optional `plan` (list of `fact`/`complete` steps), `max_agents`, `max_steps`, `credit_budget`, `model`, `prompt`. Requires `X-Holosol-Session: hs_...` (format checked; charged on aichat). Returns run state and `next_calls`. |
| GET | `/cairn/runs` | List runs with state, workers, spend, steps, next_calls. Optional `status` filter. |
| GET | `/cairn/runs/next` | Keeper-only (loopback + `X-Cairn-Keeper-Token`): returns the next API call to execute for the oldest queued/running run. |
| GET | `/cairn/runs/stats` | Counts by status, total credits charged, paid calls, active runs. |
| GET | `/cairn/runs/{id}` | Full run state: run, project summary, workers, spend, charges, steps, next_calls. |
| GET | `/cairn/runs/{id}/progress` | Caller peek: progress percent/step count, board summary (derived facts + open intents), workers with active count, spend, recent steps, next_calls. |
| GET | `/cairn/runs/{id}/stream` | Server-sent events (`text/event-stream`) progress stream; emits `event: progress` on state changes and `event: done` at terminal status. `max_seconds` optional. |
| GET | `/cairn/runs/{id}/board` | Full fact/intent/hint board for the run's project. |
| GET | `/cairn/runs/{id}/workers` | Agent roster: name, role, status, joined step, steps done, last fact. |
| GET | `/cairn/runs/{id}/charges` | Billing ledger for the run: credits, quote micro-USD, remaining credits, receipt, receipt sha256, raw response, pricing metadata. |
| GET | `/cairn/runs/{id}/plan` | Plan steps with status (`done`/`active`/`pending`) and current index, or auto-mode config. |
| GET | `/cairn/runs/{id}/events` | Ordered run steps (`after` event id, `limit`). |
| POST | `/cairn/runs/{id}/hints` | Inject a hint mid-run; accepted by the engine for active/stopped/completed projects. |
| POST | `/cairn/runs/{id}/step` | Execute one step. Public callers must present the matching `X-Holosol-Session`; keeper authenticates with `X-Cairn-Keeper-Token` from loopback. |
| POST | `/cairn/runs/{id}/resume` | Replace session key and/or raise `credit_budget`/`max_steps` and re-queue a blocked run. |
| POST | `/cairn/runs/{id}/cancel` | Cancel an active run (owner session or keeper). |

### Example `next_calls` in a response

```json
[
  {
    "rel": "continue",
    "method": "POST",
    "url": "https://rpc.holosol.xyz/cairn/runs/run_005/step",
    "headers": {"X-Holosol-Session": "<caller-session>", "Content-Type": "application/json"},
    "body": {},
    "note": "Server keeper also continues automatically while the run is funded and active."
  },
  {
    "rel": "progress",
    "method": "GET",
    "url": "https://rpc.holosol.xyz/cairn/runs/run_005/progress",
    "headers": {},
    "body": null
  },
  {
    "rel": "stream",
    "method": "GET",
    "url": "https://rpc.holosol.xyz/cairn/runs/run_005/stream",
    "headers": {"Accept": "text/event-stream"},
    "body": null
  },
  {
    "rel": "state",
    "method": "GET",
    "url": "https://rpc.holosol.xyz/cairn/runs/run_005",
    "headers": {},
    "body": null
  }
]
```

## Keeper loop

`/usr/local/bin/cairn_keeper.py` on lt-1 (`cairn-keeper.service`) calls `GET http://127.0.0.1:17426/runs/next` with `/etc/cairn/keeper.token`. Each response contains `next_calls`; the keeper executes the returned call (`POST /runs/{id}/step`), takes the new `next_calls`, and repeats until the run reaches completed or a blocked state. With no active runs it sleeps 0.4s. Run state, plan index, worker roster, charges and receipts live in SQLite (`runs`, `run_charges`, `run_steps`), so runs resume after keeper restarts. chi-1 is a pull-replica of the SQLite DB and protocol store; only lt-1 runs the keeper.

Auto mode (no plan) derives facts with paid model calls and eventually completes the project; plan mode executes caller-supplied `fact`/`complete` steps with optional paid calls (`paid_call: true`), so a caller can pay for one step or many.



## Live research tools, citation gate, and billing guards

Plan steps now support `tools` and `use_model_output`, and `POST /cairn/runs` accepts `research_mode` and `require_sources`.

- Tool types: `{"type":"fetch","url":"https://..."}` (public HTTP/S only, DNS + per-redirect SSRF guard, 1.5 MB cap, HTML text extraction) and `{"type":"rpc","method":"getInflationRate","params":[]}` (whitelisted Solana JSON-RPC via public mainnet endpoints).
- Every tool execution is stored in `run_sources` with url, final_url, http status, content type, fetched_at, sha256, bytes, title, excerpt, content. Successful sources are recorded in `run_citations`.
- Citation gate: when `research_mode` is true or any step has tools, a fact step fails closed (`research_gate_failed`) if no live source was fetched successfully. Research mode also requires every plan step to have `paid_call: true` and every fact step to have tools. Completion fails closed unless every fact step has at least one live citation and a valid paid call receipt, and the complete step has a valid paid call.
- Model prompts include fetched source excerpts with URLs and sha256; fact/completion descriptions append the live source citation line. `use_model_output` allows a step conclusion to use the model response (still citation-appended).
- New endpoints: `GET /cairn/runs/{id}/sources` (`?full=1` includes text) and `GET /cairn/runs/{id}/citations`; `next_calls` adds a `sources` call.
- Billing guards: aichat worker now retries pricing fetch 3x with a 30s cache and returns HTTP 503 `pricing_unavailable` instead of charging without a quote; Solana slot fetch retries 4x across 3 RPC endpoints before signing. The run API records a charge as a billing anomaly and fails the run if `credits_charged <= 0`, `quote_micro_usd <= 0`, or `X-Holo-Receipt` is missing, so a run can never complete with a null receipt or zero-micro-USD quote.

Live verification:

- `results/cairn_research_tool_probe.json`: run_064/proj_069 research_mode run: live `getInflationRate` RPC fetched (sha256 recorded), 2 paid calls (intake + synthesizer) each 2 credits at 101 and 112 micro-USD quotes, both receipts verified, 1 source + 1 citation, facts cite source URL + sha256, all checks true.
- `results/cairn_research_gate_probe.json`: run_065 negative probe with a 404 fetch: failed closed with `research_gate_failed`, project stayed active, 0 credits charged, all checks true.

## Failure and fix history

- `run_001` failed with `UnboundLocalError` in the paid-call helper closure (local `row` assignment). Fixed in `runs.py` and redeployed.
- During the 57-item batch, one item (C07, run_049) charged 4 credits but came back without `X-Holo-Receipt`. Root cause: `__holoFinalizedSlot()` in `aichat-edge-compat` returned 0 when both Solana slot RPC calls timed out in a cold isolate, so `__holoReceiptHeader()` returned null. Fixed in `worker_patches/aichat_edge_compat_holoio_chat.js` (3 attempts, 2.2s timeout, cached slot fallback) and deployed. Repair run `run_062` on project `proj_067` charged 2 credits at 112 micro-USD quote and its receipt verified with `replay_check`; batch evidence records 56/57 primary receipts plus 1/1 repair receipt, so 57/57 items have a verified paid receipt. The batch Space final HEAD reflects the repair state honestly.

## Evidence

- API live test: `results/cairn_run_api_test.json` (all checks true: auto + plan runs, workers growth, charges, next_calls, progress/board/workers/charges/plan/events/stats/hints/stream, 403 session checks, replay-verified receipt).
- 57-item batch: `results/cairn_batch/run.json`, `progress.json`, `repair.json`, `index.html`; source `scripts/cairn_batch_run.py`, `scripts/cairn_batch_repair.py`; Space `staccs/cairn-batch-001`.
