# Live 2.9 route trace on production chat path (R26 / L06)

`holoio-openai-adapter` on lt-1 and chi-1 now computes a live 2.9 WAN router trace for every successful `/v1/chat/completions` request (JSON and SSE).

## What the production path does per chat request

1. Builds a live manifest from the current registry model catalog (`/v1/models`) as experts with 2-layer prototype vectors derived from live model/category metadata (`holoio.xmemory.hash_embed`), and live nodes `lt-1` and `chi-1` with measured TCP RTT (`_measure_rtt_ms`).
2. Runs `swarm/router_wan.py` `route()` (2.1-2.8: global node hop with RTT penalty, per-token/per-layer local Arrow choices, fixed-point int16 scores, hysteresis, chunk migration/re-prefill flags, share cap, tie-break) with `chunk_size=4`, `top_k=2`, `global_mode=request`.
3. Builds a real CBOR trace Merkle tree over every per-token/per-layer choice leaf (`swarm/global_hop_trace.py` `make_trace_leaf` + `TraceMerkleTree`); root is `router_trace_root`. `router_trace_hash` is the `router_wan.router_trace_hash` over the same chunks/choices.
4. Audits via 2.9 beacon: fetches finalized Solana slot + blockhash, derives `slot_hash_sha256` and `seed = bribe_v09.slot_hash_seed(slot_hash_sha256)`, computes `audit_ticket`, `audit_fraction`, and `is_audited(receipt_id, seed, p_audit=0.01)`.
5. Signs these fields into the hr1 Ed25519 receipt (`X-Holo-Receipt`):
   - `router_trace_root`, `router_trace_merkle_root`, `router_trace_hash`
   - `router_nodes`, `router_manifest_slot`, `router_chunks`, `router_migrations`
   - `router_audit_seed`, `router_audit_p_audit`, `router_audit_ticket`, `router_audited`
   - `router_trace_record` = `/holoio/v1/route/traces/<root>`
6. Adds response headers `X-Holoio-Router-Trace-Root`, `X-Holoio-Router-Trace-Hash`, `X-Holoio-Router-Audited`.
7. Persists trace record under `/var/lib/holoio/router_traces/<root>.json`.
8. Public signed lookup: `GET https://rpc.holosol.xyz/holoio/v1/route/traces/<root>` returns full trace record with hr1 Ed25519 receipt.

## Trace record contents

- schema `holoio/router-trace/1`, `trace_root`, `router_trace_hash`, `receipt_id`, `slot` (manifest slot), `finalized_slot`, `f_version`, `pool`, `request_id`, `prompt_sha256`
- `nodes` selected per chunk, `nodes_considered` (`lt-1`, `chi-1`), `node_rtt_ms`
- `chunks` with node scores, migration/re-prefill flags, candidates_scored, and per-token/layer choices (experts + int16 weights)
- `leaf_hex` (all CBOR leaves), `leaf0_proof` (Merkle path to root)
- `audit` with beacon slot/blockhash/rpc, slot hash sha256, seed, p_audit, ticket, audited, fraction
- `verification`: `trace_replay_ok`, `spot_check_ok`, `trace_consistency`, `merkle_proof0_ok`
- `proto_source`: live registry model catalog, deterministic hash_embed prototypes over live model/category metadata, measured lt-1/chi-1 RTTs; `canonical: false`

## Honest boundary

- The route trace is computed on the live production request path from live node RTTs and the live model registry; prototype vectors are deterministic hash embeddings of live model/category metadata, not hidden-state activations from model weights.
- Upstream inference is still performed by aichat.fyi edge; the WAN router trace is attached/audited and signed on every served call, not a cross-node KV migration runtime.
- No staked verifier network/slashing is implied by `router_audited`; it records beacon-based audit selection.

## Conformance

`scripts/conformance_r26_route_trace.py` -> `results/r26_route_trace_conformance.json` 8/8 true:
- chat HTTP 200 + holo-gw Ed25519 receipt valid, D07 `trace_root` still recomputes
- receipt carries router trace Merkle root/hash/audit fields and headers match
- trace lookup HTTP 200 + signed holo-gw receipt valid
- trace record recomputes CBOR Merkle root and leaf0 proof
- trace record recomputes `router_wan.router_trace_hash` from chunk choices
- audit beacon/ticket/audited recompute from finalized slot blockhash + receipt_id
- verification flags consistent (`trace_replay_ok`, `spot_check_ok`, `trace_consistency.ok`, `merkle_proof0_ok`)

D07 receipt field conformance rerun remains 4/4 true.

## Files

- `scripts/holoio_openai_adapter.py`: `_live_route_trace()`, receipt/header attachment in chat handler, `GET /holoio/v1/route/traces/<root>`, `make_receipt_header(extra_fields=, receipt_id=)`.
- `swarm/router_wan.py`, `swarm/global_hop_trace.py`, `swarm/bribe_v09.py` deployed to `/opt/holoio-bench/swarm/` on lt-1 and chi-1.
- Caddy route `/holoio/v1/route/*` -> adapter 17430 on both nodes.
