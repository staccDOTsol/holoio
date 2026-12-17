# RESULT — gap_k03 (K03)

**Item:** K03 — Challenge: challenge posts bond returned+bounty beta if upheld, burned if frivolous live
**Section:** 18 / SPEC_HOLOIO §18.1 item 3 (and SPEC.md line 336)
**Priority:** low
**Proposed status:** **partial** (was `miss`)

## Justification

K03 requires the bonded coin challenge to be **live**. It is still not deployed
on `https://rpc.holosol.xyz`: on 2026-12-17 public probes returned 404 for
`POST/GET /holoio/v1/challenge`, `POST /holoio/v1/bond`, `/holoio/v1/stake`,
`/holoio/v1/staking`, and `/holoio/v1/twap`; `/holoio/openapi.json` (121 paths)
still has only the ONNX weight-challenge paths (`/holoio/v1/onnx/challenge`,
`/holoio/v1/onnx/challenge/verify`). So the strict live criterion is **not met**
and this cannot honestly be marked pass.

It is advanced substantially beyond miss with a real, deployable implementation
and reproducible evidence:

- Exact raw-unit WIRE challenge escrow service implementing both required
  outcomes: upheld = challenge bond returned + β bounty from slashed accused
  bond and `(1-β)` burned; frivolous = challenge bond burned and accused bond
  untouched (plus unbonded-accused receipt marked failed, β=5000 bps).
- Real loopback HTTP server exercised end-to-end over TCP with Ed25519
  arbiter-signed resolutions, bond deposits, insufficiency/overcommit
  rejections, invalid signature rejection, duplicate-resolution rejection, and
  persistent JSON state.
- Live Solana read-only verification: WIRE Token-2022 mint
  `CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump` (symbol WIRE, decimals 6,
  supply 964187555.052721 WIRE <= 1B, mint/freeze/metadata update authorities
  null) plus the service's tx verifier parsed real finalized WIRE Token-2022
  transfer and burn transactions on mainnet.
- `solana` settlement mode implemented (verifies finalized bond/burn/payout tx
  signatures via RPC; returns 202 settlement_plan until txs are supplied);
  only read-only verification was run live, no on-chain challenge was executed.
- Honest `live_deployed=false` and `settlement_basis=local_ledger_simulation`
  in all evidence.

## Files added / changed

Added:
- `swarm/coin_challenge.py` — K03 service logic, exact raw WIRE math, Ed25519
  arbiter signature payload, Solana WIRE mint/tx read-verification, ledger and
  solana settlement modes, OpenAPI fragment.
- `scripts/coin_challenge_server.py` — standalone HTTP service exposing
  `/holoio/v1/challenge*` and `/holoio/v1/bond*`.
- `scripts/coin_challenge_conformance.py` — live probe + live Solana read
  checks + loopback HTTP E2E generator.
- `tests/test_coin_challenge.py` — 18 unit tests.
- `docs/COIN_CHALLENGE.md` — design, API, reproduce commands, limitations.
- `results/coin_challenge_conformance.json` — machine-readable evidence.
- `swarm/coin_spec.py`, `swarm/__init__.py` — fetched from GitHub `main`
  (`staccDOTsol/holoio`) because this worker snapshot lacked `swarm/`; this
  also unblocked the existing `tests/test_coin_spec.py` in this cwd.

No existing production/running service or external path was modified.

## Commands run

```bash
cd /root/holoio-swarm/workers/gap_k03

# unit tests (new)
/root/holoio/.venv/bin/python -m unittest tests.test_coin_challenge -v
# -> Ran 18 tests ... OK

# new + pre-existing coin spec tests
/root/holoio/.venv/bin/python -m unittest tests.test_coin_challenge tests.test_coin_spec
# -> Ran 66 tests ... OK (skipped=1)

# conformance (live probes + live Solana read checks + loopback HTTP server E2E)
/root/holoio/.venv/bin/python scripts/coin_challenge_conformance.py
# -> results/coin_challenge_conformance.json
#    all_checks_true=true, checks_passed=26/26, live_deployed=false
```

Also manually probed live endpoints with Python `urllib` and
`https://rpc.holosol.xyz/holoio/openapi.json` (results captured in conformance
JSON).

## Test counts

- `tests/test_coin_challenge.py`: **18/18 passed**.
- `tests/test_coin_challenge.py` + `tests/test_coin_spec.py`: **66 tests, 65
  passed, 1 skipped**.
- `scripts/coin_challenge_conformance.py`: **26/26 checks true**.
- No failed checks in final run.

## Exact evidence paths

- `results/coin_challenge_conformance.json` — 26 checks, live probes, live WIRE
  mint info, live tx verification details, full HTTP lifecycle request/response
  bodies, persisted state summary, `live_deployed=false`.
- `swarm/coin_challenge.py`
- `scripts/coin_challenge_server.py`
- `scripts/coin_challenge_conformance.py`
- `tests/test_coin_challenge.py`
- `docs/COIN_CHALLENGE.md`

Key evidence values in `results/coin_challenge_conformance.json`:
- Live probes: `POST /holoio/v1/challenge` = 404, `GET /holoio/v1/challenge` =
  404, `POST /holoio/v1/bond` = 404; `POST /holoio/v1/onnx/challenge` = 200
  (`holoio/weight-challenge/1`); OpenAPI coin-like paths only ONNX weight
  challenge.
- Live WIRE: `token_2022=true`, `symbol="WIRE"`, `decimals=6`,
  `supply_raw=964187555052721`, authorities `null`.
- Live Solana verifier: accepted finalized transfer tx `5B8cxQa...`
  (`to_delta_raw=117562312053`) and finalized burn tx `ZRA9gVnt...`
  (`burned_raw=117562312053`, `burn_instruction_seen=true`).
- Loopback HTTP E2E: upheld challenge 2 WIRE bond → returned 2 WIRE + 25 WIRE
  bounty, 25 WIRE burned; frivolous 3 WIRE bond → 3 WIRE burned and 20 WIRE
  accused bond untouched; unbonded accused → challenge bond returned, 0 bounty,
  receipt marked failed; totals `total_burned_raw=28000000`,
  `total_bounty_raw=25000000`.

## Remaining gap

1. **Live deployment** of the challenge service to `https://rpc.holosol.xyz`
   (route + process + OpenAPI merge). This worker was constrained to its cwd;
   the public endpoints remain 404 and `live_deployed=false`.
2. **Live on-chain challenge execution**: requires deploying `solana` mode with
   an escrow keypair, arbiter keypair, and funded WIRE accounts. No real
   challenge bond/burn/bounty tx was sent; only historical WIRE txs were read
   and verified live.
3. No live public challenge has been posted/resolved against production.

## Live vs local/sim distinction

- **Live (actual public network):** Solana mainnet WIRE mint metadata/supply
  read; finalized WIRE Token-2022 transfer and burn tx parsing; probes of
  `https://rpc.holosol.xyz` endpoints and `/holoio/openapi.json`.
- **Local/loopback:** the HTTP challenge server on `127.0.0.1:<ephemeral>` and
  ledger settlement accounting. This is deterministic local escrow simulation,
  not an on-chain settlement.
- **Not done / not claimed:** no deployment to production, no `live_deployed=true`,
  no real on-chain coin challenge settlement.
