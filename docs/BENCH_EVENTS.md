# Bench live signed-item SSE stream (G11)

Public endpoint: `GET https://rpc.holosol.xyz/holoio/v1/bench/events`
(alias: `GET /holoio/v1/bench/stream`)

Served by `holoio-sign-proxy.service` on lt-1 from `/mnt/holosol/bench/current.json` and
`/mnt/holosol/bench/cycles/<cycle_id>/items.jsonl`.

## Events

- `event: cycle` - full cycle snapshot (rows, counts, totals, runners, status).
- `event: summary` - `{cycle_id, items_total, items_with_sig, items_streamed_initial, all, once, tail, cycle_status, items_scored, suites_done, counts, usd_so_far}`.
- `event: item` (with `id: <cycle_id>:<suite>:<i>`) - one JSON line per bench item. Each item carries `sig` (64-byte Ed25519 hex) and the result fields. New items sign `suite`, `cycle_id`, and final `replay` together with the result; legacy items are also all verifiable (signature covers result fields, replay reconciliation mutations verified against replay=null variant).
- `event: totals` - cycle total changes while following live.
- `event: heartbeat` - 15s keepalive while following.
- `event: done` - only with `once=1`; contains `items_streamed`, `transcript_sha256` and a signed `hr1.holo-gw` receipt over the transcript bytes before the done event.

Query parameters:
- `all=1` stream all existing items from the start (otherwise only `tail` most recent).
- `tail=N` number of recent items to stream first (default 20).
- `once=1` close after initial stream + `done` receipt.
- default (no `once`) follows appended items every 0.5s and polls current totals.

Examples:
```bash
curl -N 'https://rpc.holosol.xyz/holoio/v1/bench/events?tail=20'
curl -N 'https://rpc.holosol.xyz/holoio/v1/bench/events?all=1&once=1'
```

## Conformance

`scripts/conformance_bench_events.py` -> `results/bench_events_conformance.json` 6/6 true:
- SSE HTTP 200 `text/event-stream`
- cycle snapshot streamed
- summary totals match item events (`all=1&once=1`)
- every streamed item signature verifies against pinned `docs/HOLOIO1_PUBKEY.json`
- duplicate ids are signed replay reconciliation records
- `done` event hr1 receipt verifies over transcript bytes

Latest live run: 49,939 item events streamed, 49,760 unique ids, 179 replay duplicate records, 0 invalid signatures, 23 suites; new items show full-format signatures binding suite/cycle_id/replay.

## Changes

- `scripts/holoio_sign_proxy.py`: added `_serve_bench_events` and `_do_get` route for `/holoio/v1/bench/events` and `/holoio/v1/bench/stream`.
- `scripts/bench_state.py`: `publish` now signs `suite`, `cycle_id` and final `replay` in the item signature (and re-signs a previous item if replay is marked mismatch). Deployed to lt-1 `/opt/bench/bench_state.py`; sign proxy deployed to both nodes.
