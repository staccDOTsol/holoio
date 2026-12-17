# gap_g19 — G19 live public API surface

## Item / status

- **Item:** G19 — Live public APIs surface: rpc models/run/v1/v2/bench/local-chat-abliterated and aichat.fyi
- **Proposed status:** `partial` (advanced; honest remaining live blocker on aichat.fyi `/v1/models`)
- **Justification:** All listed `rpc.holosol.xyz` surfaces were exercised live and returned valid responses, including real `holoio/v2/run` inference via GET query and live `holoio/local-chat-abliterated` chat/models/health. Ed25519 `hr1.holo-gw` receipts on `/v1/models`, `/holoio/v1/run`, and `/holoio/v2/run` verify against the pinned key and bind exact response bodies and input/output/model hashes. `aichat.fyi` root/build/health/pubkey/x402/chat gate/build gate/cairn are live, but **`aichat.fyi/v1/models` returns HTTP 500 Cloudflare `error code: 1101`** (Worker exception), and the two local-chat paths did not emit `X-Holo-Receipt` in the recorded snapshot route. These cannot be fixed from this worker without a Cloudflare/gateway deploy.
- **Priority:** med

## Files changed / added

Added (all under `/root/holoio-swarm/workers/gap_g19`):
- `scripts/conformance_g19_live_surface.py` — read-only live probe (33 checks, Ed25519 receipt verification, honest findings)
- `results/g19_live_surface_conformance.json` — live evidence snapshot, 2026-12-17T22:28:50Z
- `tests/test_g19_live_surface.py` — offline unit tests for verifier + artifact consistency
- `docs/LIVE_SURFACE_G19.md` — surface table, findings, reproduce commands, limitations
- `docs/HOLOIO1_PUBKEY.json`, `docs/AICHAT_EDGE_PUBKEY.json` — absent in this worker snapshot; fetched from `https://raw.githubusercontent.com/staccDOTsol/holoio/main/docs/...` per instructions (pins verified against live `rpc.holosol.xyz/holoio/v1/pubkey` and `aichat.fyi/.well-known/holoio-pubkey.json`)
- `RESULT.md` — this file

No existing code modified; no deployment performed.

## Commands run

```bash
# live probes (manual curl + python probes during investigation)
curl -sS -m 20 https://rpc.holosol.xyz/v1/models
curl -sS -m 20 https://rpc.holosol.xyz/holoio/v1/bench
curl -sS -m 20 https://rpc.holosol.xyz/holoio/v1/pricing
curl -sS -m 20 https://rpc.holosol.xyz/holoio/v1/payments/index
curl -sS -m 30 "https://rpc.holosol.xyz/holoio/v2/run?task=echo&src=6869"
curl -sS -m 30 -X POST -H 'content-type: application/json' -d '{"task":"echo","src_hex":"6869"}' https://rpc.holosol.xyz/holoio/v2/run
curl -sS -m 30 "https://rpc.holosol.xyz/holoio/local-chat-abliterated/v1/models"
curl -sS -m 60 -X POST -H 'content-type: application/json' -d '{"model":"Qwen/Qwen3.5-0.8B-abliteration-v3","messages":[{"role":"user","content":"hi"}],"max_tokens":8}' https://rpc.holosol.xyz/holoio/local-chat-abliterated/v1/chat/completions
curl -sS -m 25 https://aichat.fyi/v1/models   # repeated: HTTP 500 error code: 1101
curl -sS -m 25 https://aichat.fyi/health
curl -sS -m 25 https://aichat.fyi/.well-known/holoio-pubkey.json
curl -sS -m 25 https://aichat.fyi/.well-known/x402.json
curl -sS -m 40 -X POST -H 'content-type: application/json' -d '{"model":"auto",...}' https://aichat.fyi/v1/chat/completions   # 402 payment_required
curl -sS -m 30 -X POST -H 'content-type: application/json' -d '{"prompt":"hi","title":"t","duration":"run"}' https://aichat.fyi/api/build/run   # 402
curl -sS -m 30 -X POST -H 'content-type: application/json' -d '{"build_id":"probe-g19","visibility":"private",...}' https://aichat.fyi/api/build/cairn   # 200 ok, cairn_used false
curl -sS -m 20 https://raw.githubusercontent.com/staccDOTsol/holoio/main/docs/HOLOIO1_PUBKEY.json -o docs/HOLOIO1_PUBKEY.json
curl -sS -m 20 https://raw.githubusercontent.com/staccDOTsol/holoio/main/docs/AICHAT_EDGE_PUBKEY.json -o docs/AICHAT_EDGE_PUBKEY.json

# reproducible probe + offline tests
/root/holoio/.venv/bin/python scripts/conformance_g19_live_surface.py
/root/holoio/.venv/bin/python -m unittest -v tests.test_g19_live_surface
```

## Test / check counts

- **Live probe:** 33 checks, **30 passed / 3 failed**; `all_checks_true=false`; `proposed_status=partial`; probe exit code 1 by design when any live check fails.
  - Failed: `aichat_v1_models_200`, `rpc_local_chat_abliterated_receipt_ed25519_valid`, `rpc_local_chat_control_receipt_ed25519_valid`.
  - Findings recorded: `AICHAT_V1_MODELS_500`, `ABLITERATED_LOCAL_NO_RECEIPT`, `LOCAL_CHAT_CONTROL_NO_RECEIPT_IN_CURRENT_ROUTE`, `V2_RUN_IS_GET_QUERY_NOT_POST`, `AICHAT_HEALTH_PUBKEY_DIFFERS`.
- **Offline unit tests:** **11/11 passed** (`unittest`, 0.003s). (`pytest` is not installed in the shared venv; used stdlib `unittest`.)

## Exact evidence paths

- `results/g19_live_surface_conformance.json` — full live snapshot: every endpoint status/bytes/seconds, 33 checks, receipt verification details, findings, details.
- `docs/LIVE_SURFACE_G19.md` — human-readable summary.
- `scripts/conformance_g19_live_surface.py` — reproducible probe.
- `tests/test_g19_live_surface.py` — offline tests.
- `docs/HOLOIO1_PUBKEY.json`, `docs/AICHAT_EDGE_PUBKEY.json` — pinned verification keys.

## Remaining gap

1. `https://aichat.fyi/v1/models` is down with Cloudflare Worker exception `error code: 1101` (HTTP 500). `/health` still reports `models_count:4`; `/openrouter/v1/models` and `/api/v1/models` return 200 with `data:[]`. Closing requires deploying/fixing the `aichat-edge-compat` Cloudflare Worker — blocked locally (no deploy credentials in this worker).
2. `X-Holo-Receipt` coverage on `/holoio/local-chat-abliterated` (and `/holoio/local-chat`) is route-dependent: in the recorded snapshot both routed `primary` via `runpod-gpu` with no receipt header, while an earlier manual probe that day returned a valid Ed25519 receipt on `/holoio/local-chat`. Closing needs gateway routing/signing fix on the runpod-gpu primary fallback path.
3. `/holoio/v2/run` uses GET query parameters (`?task=&src=<hex>`), not JSON POST (POST -> 405). This is now documented and exercised live; no API change was made.
4. `aichat.fyi/health` advertises a separate `receipt_pubkey` (`7b925474...`, bip340 `qwr1`) distinct from the Ed25519 `aichat-edge` hr1 key; recorded as info only.

## Live vs local/sim distinction

- **Live (read-only):** all endpoint probes, receipt signature verification against pinned public keys, aichat 402/cairn gates, and the recorded `results/g19_live_surface_conformance.json`.
- **Local/offline:** `tests/test_g19_live_surface.py` (generated-key verifier tests + artifact schema/consistency checks), the probe script itself, and docs.
- **`live_deployed`:** `false` — this worker deployed nothing; no paid/prepaid-key chat request was executed (only no-key gates and no-auth local paths).
