# K08 Result — per-domain p from 7-day TWAP

## Item
- **ID:** K08 (SPEC §18.4 / §2.9.8)
- **Title:** Security: per-domain p = kickback_cap / bond_value (7-day TWAP), clamped [1%,10%], warm-up no listing, no spot fallback
- **Proposed status:** **partial** (maximally advanced locally; live per-domain gate not deployed)
- **Justification:** Full spec-conformant local implementation now exists with real tests and reproducible evidence: `fee_ref` median over anchored 7-day receipts, `kickback_cap = κ·fee_ref` (κ=50, raise-only), 7-day time-weighted TWAP, `p = clamp(kickback_cap / bond_value, 1%, 10%)`, stop-new-listing above 10% with challenge path open, strict warm-up `p=undefined` / no listing / no spot fallback, and §2.9.8 stake sizing at the same TWAP. 85 unit tests and 22 simulation checks pass. However, no live per-domain `p`/listing endpoint exists and the live WIRE pools are <7 days old with no WIRE/USDC pool, so the live 7-day TWAP and live per-domain gate remain absent. Live payments index does correctly report the warm-up (`twap_7d_usd=null`, spot never substituted), and candidate live routes return 404.

## Files added/changed
- `holoio/security_p.py` (added) — deterministic K08 policy engine + pure local HTTP route handler.
- `swarm/coin_spec.py` (added baseline dependency fetched from `staccDOTsol/holoio@main`; worker snapshot lacked `swarm/`). sha256 `8e85a59cec1398c35ea74e122c3110ae4909b1ba9c384166d151f99711142f51`; existing `tests/test_coin_spec.py` passes 48/48 against it.
- `scripts/k08_twap_p_sim.py` (added) — deterministic 22-check evidence generator.
- `scripts/k08_live_probe.py` (added) — read-only public live probe (rpc.holosol.xyz, OpenAPI, DexScreener, Solana RPC).
- `scripts/k08_security_p_service.py` (added) — local stdlib HTTP contract (`GET /holoio/v1/twap`, `GET /holoio/v1/security/domains`, `POST /holoio/v1/security/evaluate`), binds 127.0.0.1 only.
- `scripts/k08_local_http_smoke.py` (added) — spawns local service and verifies routes.
- `tests/test_k08_security_p.py` (added) — 37 tests.
- `docs/K08_SECURITY_P.md` (added) — rule, API, live evidence, honest gap.
- Evidence added: `results/k08_twap_p.json`, `results/k08_live_probe.json`, `results/k08_local_http_smoke.json`, `results/coin_sim.json`.

## Commands run (reproducible)
```bash
cd /root/holoio-swarm/workers/gap_k08
/root/holoio/.venv/bin/python scripts/k08_twap_p_sim.py
/root/holoio/.venv/bin/python scripts/k08_local_http_smoke.py
/root/holoio/.venv/bin/python scripts/k08_live_probe.py
/root/holoio/.venv/bin/python scripts/coin_sim.py
/root/holoio/.venv/bin/python -m unittest tests.test_k08_security_p tests.test_coin_spec -v
```
Also manually ran the local HTTP service on 127.0.0.1:18808 with curl:
- `GET /holoio/v1/twap` -> HTTP 200, `ready=false`, `twap_usd=null`, `fallback_to_spot=false`.
- `POST /holoio/v1/security/evaluate` with 3-day observations + `spot_usd=0.5` -> HTTP 200, `p=null`, `new_expert_listing_allowed=false`, `spot_supplied=true`, `spot_used=false`, `fallback_to_spot=false`.

## Test counts
- `tests.test_k08_security_p`: **37/37 pass**
- `tests.test_coin_spec`: **48/48 pass**
- Combined unittest run: **85 tests OK**
- `results/k08_twap_p.json`: **22/22 checks, all_checks=true**
- `results/k08_local_http_smoke.json`: **3/3 checks, all_checks=true**
- `results/k08_live_probe.json`: **9/9 checks, all_checks=true**
- `results/coin_sim.json`: **26/26 checks, all_checks=true**

## Exact evidence paths
- `results/k08_twap_p.json` — local deterministic evidence for TWAP, fee_ref median, kickback cap, clamps, warm-up no-listing/no-spot-fallback, crash/pump behavior, stake floor, local handler.
- `results/k08_local_http_smoke.json` — local HTTP server smoke over 127.0.0.1.
- `results/k08_live_probe.json` — live read-only probe + hashes of fetched endpoints, live warm-up state, candidate route 404s, OpenAPI path scan, DexScreener pair ages/quote assets, Solana getTokenSupply.
- `results/coin_sim.json` — existing coin spec simulation rerun, all 26 checks pass.
- `docs/K08_SECURITY_P.md` — human-readable implementation and live-status summary.

## Live evidence summary (read-only, 2026-12-17)
- `https://rpc.holosol.xyz/holoio/v1/payments/index`: `price.twap_7d_usd=null`, `twap_status=unavailable_pair_age_lt_7d`, pair age ~61.5k s (<7d), and note "spot is never substituted for TWAP". `bonded_supply.staking_live=false`, `bonded_wire=0`.
- Live OpenAPI has no paths matching twap/stake/staking/bond/security/domain.
- Live probes all 404: `/holoio/v1/twap`, `/holoio/v1/staking`, `/holoio/v1/stake`, `/holoio/v1/bond`, `/holoio/v1/security/domains`.
- `/holoio/v1/cairns/policy`: stake tier enabled for rate limits with live WIRE SPL balance check; not per-domain `p` or TWAP.
- DexScreener: all 4 live WIRE pairs are ~60.7k–62.2k s old (all <7d) and all quote Wrapped SOL, not USDC; no WIRE/USDC pool exists.
- Solana mainnet `getTokenSupply`: `964187555.052721 WIRE`, decimals 6, matching the live index.
- Applying the local engine to the live feed state (no TWAP, live spot supplied) gives `p=null`, `new_expert_listing_allowed=false`, `fallback_to_spot=false`.

## Remaining gap
1. No live 7-day on-chain pool history yet (live WIRE pools are <7 days old at probe time), and no WIRE/USDC pool (spec asks for coin/USDC pool TWAP; live pairs quote SOL).
2. No deployed per-domain `p` / listing gate endpoint on `rpc.holosol.xyz`; live OpenAPI/routes have no twap/stake/bond/security endpoints, and staking/bonded supply is absent.
3. This worker did not deploy anything live (`live_deployed=false`); the implementation and HTTP service are local/reproducible only.

## Live vs local/sim distinction
- **Live (read-only probes only):** `results/k08_live_probe.json`; endpoints `rpc.holosol.xyz` payments index/OpenAPI/cairns policy/candidate routes, DexScreener, Solana public RPC. No writes or deployments.
- **Local deterministic:** `holoio/security_p.py`, `tests/test_k08_security_p.py`, `results/k08_twap_p.json`, `scripts/coin_sim.py` -> `results/coin_sim.json`.
- **Local HTTP service (not live):** `scripts/k08_security_p_service.py` + `results/k08_local_http_smoke.json` (127.0.0.1 ephemeral port).
