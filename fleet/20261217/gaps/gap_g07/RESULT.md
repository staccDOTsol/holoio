# RESULT — gap_g07 (SPEC Goal item G07)

**Item:** G07 — Cost rules: HoloIO cost includes machine hours at billed price + x402; frontier only published numbers; list price only with published token count.

**Proposed status: `partial`** (advanced materially; not fully closed live).

**Justification:**
- Implemented the full SPEC v0.53 cost rule as executable code + validator (`holoio/bench_cost.py`) and fixed all bench writer scripts in this worker to emit separate machine-hour, x402/prepaid, total and per-item/per-correct cost components, never a zero machine cost.
- Added a live probe/audit script (`scripts/bench_cost_rules.py`) and 25 offline tests (`tests/test_bench_cost_rules.py`, 25/25 OK) covering:
  - machine hours at billed Cherry (EUR x EURUSD) or RunPod (USD) price, nonzero on measured rows;
  - x402 USDC decoding and SOL/HOLOIO conversion at the receipt slot (stale slot fails closed);
  - `payment=null` free-endpoint zero reporting;
  - machine + x402/prepaid reconciliation;
  - frontier `published_measurement` provenance, citations and no paid frontier API fees;
  - list-price gate requiring a published token count (`LIST_PRICE_WITHOUT_PUBLISHED_TOKEN_COUNT` otherwise);
  - unmatched rows never scored as frontier;
  - live-style snapshot gap detection and local enrichment of a zero-credit adapter row to a positive machine-hour cost.
- Live validation on 2026-12-17T20:32:18Z (`results/bench_cost_rules_live.json`) is honest and still fails live: `/holoio/v1/bench` cycle `20261217T040000Z` (running) has 85 rows, 40 measured cost rows, `outside=0`, no `x402` key or separate `machine_cost_usd` on any row; 40/40 measured rows flag `MACHINE_COST_COMPONENT_MISSING` and `X402_COST_NOT_REPORTED`, and `adapter_mcp_2026_07_28` is USD `0.0` (`ZERO_COST_VIOLATION`). Live free `/holoio/v1/run` receipt probe confirms `payment: null` (x402 charged = 0 on that path); live `/holoio/v1/pricing` confirms 50 micro-USD/credit.
- Local enrichment of the same live snapshot (`results/bench_cost_rules_enriched.json`) gives all 40 measured rows explicit machine+x402/prepaid components and validates `all_checks_true: true` (0 issues), including turning the zero-cost MCP row into `machine_cost_usd=4.4579825e-05`.
- Cannot flip to `pass` because (a) the live endpoint/runner deployment is not changed from this worker (no `/root/.ssh/bench_lt1` private key, and per instructions no fake live deployment), and (b) there are still 0 outside/frontier cost cells live, so real frontier cost cells with published measurements/token counts are not yet published.

## Files changed / added (all under cwd `/root/holoio-swarm/workers/gap_g07`)

Added:
- `holoio/bench_cost.py` — dependency-free cost rules, x402 conversion, row/bench validators, script scan, local row enrichment.
- `scripts/bench_cost_rules.py` — live public probe + validator + local enrichment evidence writer.
- `tests/test_bench_cost_rules.py` — 25 offline unit/integration tests.
- `docs/BENCH_COST_RULES.md` — rule spec mapping, field schema, failure codes, live evidence and limits.
- `results/bench_cost_rules_live.json` — live endpoint validation snapshot (29 KB).
- `results/bench_cost_rules_enriched.json` — local enrichment of live snapshot (146 KB, `live_endpoint_modified=false`).
- `RESULT.md` — this file.

Modified:
- `scripts/bench_state.py` — items/publish now carry `machine_cost_usd`, `x402_cost_usd`, `x402_cost_status`, `prepaid_cost_usd`, `cost_basis`; row aggregation derives components and marks missing x402 as `X402_COST_NOT_REPORTED`.
- `scripts/bench_runner.py` — decodes hr1 receipt payment, records machine cost from end-to-end ms + x402 status/cost per item.
- `scripts/bench_lm_eval_runner.py` — records machine-hour cost and `reported_zero_local_compute` x402 status per item.
- `scripts/bench_holoio1_cycle.py` — `cost_fields` now returns machine/x402/prepaid component split + total/per-item/per-correct.
- `scripts/bench_adapter_conformance.py` — adapter probe rows now include machine hours from probe wall time plus prepaid credits charge (fixes zero-cost MCP row and missing machine component for adapter rows).

## Commands run

```bash
cd /root/holoio-swarm/workers/gap_g07
/root/holoio/.venv/bin/python -m py_compile holoio/bench_cost.py scripts/bench_cost_rules.py \
  scripts/bench_state.py scripts/bench_runner.py scripts/bench_lm_eval_runner.py \
  scripts/bench_holoio1_cycle.py scripts/bench_adapter_conformance.py
/root/holoio/.venv/bin/python -m unittest tests.test_bench_cost_rules -v
/root/holoio/.venv/bin/python scripts/bench_cost_rules.py
curl -sS -m 20 https://rpc.holosol.xyz/holoio/v1/bench -o /tmp/bench_live2.json
```

## Test counts

- `tests.test_bench_cost_rules`: **25 tests run, 25 passed, 0 failed** (0.016 s).
- `py_compile`: **7 source files OK**.
- Local rule fixtures embedded in `results/bench_cost_rules_live.json`: **6/6 match expected** (3 positive cost paths + 3 required failure gates).
- Enriched live snapshot validation: **all_checks_true=true**, **0 issues** across 85 rows / 40 cost rows.

## Exact evidence paths

- `results/bench_cost_rules_live.json` — live probe: cycle `20261217T040000Z`, status `running`, rows 85, counts `{harness_pending:45, holoio_only:25, not_matched:15, outside:0}`, suites_done 35, items_scored 54990; `live_has_any_x402_key=false`; `live_has_machine_cost_component=false`; issue counts `{MACHINE_COST_COMPONENT_MISSING:40, X402_COST_NOT_REPORTED:40, ZERO_COST_VIOLATION:1}`; free `/holoio/v1/run` receipt `payment=null`, slot `482740547`.
- `results/bench_cost_rules_enriched.json` — local enrichment: 40 cost rows with machine/x402/prepaid components; adapter MCP `machine_cost_usd=4.4579825e-05`, `row_cost_usd=4.4579825e-05`; `live_deployed=false`.
- `docs/BENCH_COST_RULES.md` — field schema, failure codes, reproducible commands.
- `scripts/bench_cost_rules.py` — reproducible live probe/validator.

Note: live counts moved from the prompt's 44/25/16/0 to 45/25/15/0 while the cycle was running; that is live progress, not an error. Live `usd_so_far` is still `null` because 45 harness-pending rows have no cost yet.

## Remaining gap (exact blockers)

1. **Live per-row x402/machine cost not reported:** deployed bench endpoint/runner on chi-1/lt-1 still runs old row shape; all 40 measured rows lack `x402_cost_status`/`x402_cost_usd` and separate `machine_cost_usd`; `adapter_mcp_2026_07_28` still `row_cost_usd=0.0`. Fix is in source scripts here, but not deployed (no SSH private key in this worker; no fake deployment).
2. **No outside/frontier cost cells:** live `outside=0`. Frontier published-measurement and list-price-with-published-token-count gates are implemented and locally fixture-tested, but real published frontier cost/token/time cells are not fetched/published here (depends on G01/G09/G10 published citation work).
3. **SOL/HOLOIO x402 conversion:** implemented and unit-tested with slot-priced conversion, but no live bench row is paid in SOL/HOLOIO yet, so only fixture/local evidence exists.

## Live vs local/sim distinction

- **Live (real HTTP 200 probes on 2026-12-17):** `GET https://rpc.holosol.xyz/holoio/v1/bench`, `GET https://rpc.holosol.xyz/holoio/v1/run?task=ack&src=000000070040` (hr1 receipt decoded), `GET https://rpc.holosol.xyz/holoio/v1/pricing`.
- **Local only (not deployed):** all source script edits, `holoio/bench_cost.py`, `tests/test_bench_cost_rules.py`, `results/bench_cost_rules_enriched.json` enrichment, and fixture-based frontier/list-price validation. `live_deployed=false`; no test results or live measurements were fabricated.
