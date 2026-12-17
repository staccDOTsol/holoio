# gap_k01 — K01 result

- **Item:** K01 (section 18) — "Serve: node must bond HOLOIO coin to be routable (stake floor), no bond no traffic live"
- **Proposed status:** **partial**
- **Live deployed?** **No** (`live_deployed=false`, `live_enforced=false`). No claim of live deployment or live bond enforcement.
- **Date (probe):** 2026-12-17

## Why partial (not pass / not miss)

Implemented and tested the serve bond floor locally, wired into the registry code and exposed on deploy-ready routes, with explicit HOLOIO→WIRE token reconciliation and fail-closed semantics:

- A node is routable only with a verified Token-2022 **WIRE** bond account (spec `HOLOIO` alias → live mint `CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump`), balance ≥ floor (2.9.8 formula valued at 7-day TWAP + optional explicit hard floor, max of both), declared bond program, and verified unexpired lockup satisfying the W+2D+anchor cooldown.
- No bond / underfloor / wrong mint / wrong program / unverifiable lockup / missing TWAP all fail closed. With policy enabled and no bonds, `/v1/models` drops every model (no bond, no traffic), rewrites manifest served_models/counts/`sha256`, and filters unbonded replicas.
- Disabled policy preserves models but marks `serve_bond.enforced=false` so it is never misrepresented as enforced.
- Live state remains unenforced, so the item's **live** requirement is not yet met: live `/holoio/v1/cairns/policy` still has `stake_tier.enabled=false` (`token=HOLOIO` stale reason), live OpenAPI bond/stake paths `[]`, live bond/stake/serve-bond endpoints 404, live `/v1/models` 159 models with 0 `serve_bond` annotations, and no on-chain bond/stake program or bonded node account exists. This worker has no SSH key to chi-1/lt-1 and did not deploy.

## Live evidence (verified via public endpoints/on-chain RPC)

- Solana WIRE mint `CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump`: name `HoloWire`, symbol `WIRE`, decimals 6, supply `964187555.052721`, Token-2022 (`TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb`), mint/freeze/metadata update authority null (slot 482743866 in artifact).
- Existing work/buy-burn vault `iyS2ASZVYvW1FUBsuzbNeAmzCpxQXCavmGFBHL9zPxD`: WIRE token account `GzRDnQ5qoDmefSEatTUvtr9ViJoGGV41aCwXcseKMbEy` with `1284766.459217` WIRE (context only — **not** a serving-node bond).
- Live OpenAPI: 44 paths, bond/stake paths `[]`.
- Live probes false: `/holoio/v1/bond`, `/challenge`, `/stake`, `/staking`, `/twap`, `/holoio/v1/serve/bond-policy`, `/holoio/v1/serve/bonds`.
- Live `/v1/models`: 159 models, 0 with serve-bond metadata.

Exact artifact: `results/k01_serve_bond_live_probe.json`.

## Files changed / added

- **Added** `holoio/serve_bond.py` — token alias resolution (HOLOIO→WIRE), 2.9.8/2.9.9 floor + lockup math, parsed Token-2022 account verification, on-chain RPC reader, per-node decision, registry gate, honest enforcement report.
- **Modified** `scripts/holowire_registry.py` — integrated `_apply_serve_bond` into `build()`, added `/holoio/v1/serve/bond-policy`, `/holoio/v1/serve/bonds`, `/holoio/v1/serve/bond-status` handler routes + OpenAPI entries; updated local cairn policy to reflect live WIRE token and honest disabled reason while keeping `token=HOLOIO` + `no_pow`.
- **Added** `scripts/k01_serve_bond_probe.py` — live Solana/API probe + synthetic local gate checks + local registry route test.
- **Added** `tests/test_k01_serve_bond.py` — 25 tests.
- **Added** `docs/K01_SERVE_BOND.md` — design, token reconciliation, deployment contract, evidence, blockers.
- **Added** `results/k01_serve_bond_live_probe.json` — live/local evidence artifact.

## Commands run

```bash
cd /root/holoio-swarm/workers/gap_k01
/root/holoio/.venv/bin/python scripts/k01_serve_bond_probe.py          # rc=0
/root/holoio/.venv/bin/python -m unittest tests.test_k01_serve_bond -v # rc=0
python3 -m py_compile holoio/serve_bond.py scripts/k01_serve_bond_probe.py scripts/holowire_registry.py tests/test_k01_serve_bond.py
```

## Test counts

- `tests.test_k01_serve_bond`: **25 tests, 25 passed, 0 failed, 0 skipped** (including live-probe artifact honesty test).
- Probe local checks: 5/5 true; local registry route test ok (policy 200, status 200, `live_deployed=false`).
- No live tests/deployments claimed.

## Local vs live/sim distinction

- **Live verified:** Solana WIRE mint metadata/supply/authorities via public RPC; live API policy/OpenAPI/probes/models; existing work vault WIRE balance.
- **Local/synthetic:** all gate-admission, floor, lockup, registry-drop and registry-route tests use synthetic fixtures explicitly labeled `SYNTHETIC_LOCAL_FIXTURE_NOT_ONCHAIN`; they prove code behavior only, not live bonding.
- **Not live:** serve bond enforcement is not deployed; live policy remains disabled; no node bond exists on-chain.

## Remaining gap / exact blocker

1. Deploy updated registry/gateway to chi-1/lt-1 (no SSH key for those hosts in this worker; `root@185.8.107.229` returned `Permission denied (publickey,password)`).
2. Create/verify an on-chain lockup/stake program (or other verified lockup mechanism) and register at least one bonded node WIRE token account; none exists today.
3. For full 2.9.8 stake sizing, a 7-day WIRE/USDC TWAP and outside verifier are required; the code fails closed until then and never substitutes spot.
4. Live policy `stake_tier` reason/token naming would also need redeploy to switch from stale "HOLOIO coin not launched" to WIRE + enforced bond floor.
