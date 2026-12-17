# K04 — Cairn tier: staked keys get swarm rate limits; anonymous public limits live

## Proposed status: **pass** (K04 scope, live deployed + verified; see honest limits)

Justification:

- `GET https://rpc.holosol.xyz/holoio/v1/cairns/policy` (signed `X-Holo-Receipt`) now reports
  `stake_tier.enabled=true`, `tier=staked`, `token=HOLOIO`, `no_pow=true`, and
  `rate_limits.enforced=true`, `anonymous_limits_live=true`, `staked_swarm_limits_live=true`.
- Live anonymous public limit is enforced on `POST /holoio/v1/cairns`: a fresh anonymous Ed25519 key
  got `200`, `200`, `429 rate_limited` (only 2 posts stored; `Retry-After` + `X-Holoio-Rate-*` headers present).
- Live staked swarm limit is enforced: the configured staked verifier key (`holoio-ca5-verifier-1`,
  in `staked_keys`) posted 4 cairns concurrently and all 4 returned `200` with
  `X-Holoio-Rate-Tier: staked`, `X-Holoio-Rate-Limit: 60`, `X-Holoio-Rate-Window-S: 60`,
  tokens/remaining decremented from 60 (observed remaining [59, 57, 56, 58], sorted [56, 57, 58, 59]); all 4 stored (no lost posts).
- Live 429/200 headers, duplicate re-post idempotency (`200 duplicate:true` after quota exhausted, not 429),
  persisted rate-limit state file `/var/lib/holowire/cairn_rate_limits.json`, and live on-chain WIRE SPL
  balance lookup for unknown keys (`bond_balance_raw=0` -> anonymous) were verified in the same live run.
- Live CA3 conformance still passes 6/6 and live CA5 verifier flow passes 9/9 after coordinating CA5's
  retract with the newly enforced anonymous public limit (fresh challenger key; SPEC §13 allows anyone to retract).

Honest scope note: the HOLOIO coin is not launched, so the spec's HOLOIO bond cannot be enforced yet.
The live stake tier is enabled with (a) the two configured operator verifier keys and (b) a live
on-chain WIRE SPL balance check (`bond_asset=WIRE`, mint `CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump`,
minimum 1,000 WIRE) as the interim bond rail. K01–K03 (HOLOIO stake/slash programs) remain not launched.

## Live deployment (real, verified)

- Host: lt-1 (`84.32.151.122`), systemd unit `holowire-registry.service`
- Deployed file: `/opt/holoio-bench/holowire_registry.py` (sha256 `140bfd7f8edb9dc047e058ae693151fbe5fde288b0a751b02e9e47cbce639611`,
  identical to `scripts/holowire_registry.py`; backups `.bak-k04-1797540442`, `.bak-k04-1797540548`, `.bak-k04-1797540627`)
- Live config: `/etc/holowire/stake_tier.json` (backup `.bak-k04-1797540442`) with `enabled=true`,
  `staked_keys=[c11e8146…, 161e6572…]`, `onchain_spl_check=true`, WIRE mint / min bond, rate limits.
- Service restarted and `GET http://127.0.0.1:17423/health` + live public policy verified after restart.
- Note: other gap workers concurrently edit/deploy the same `/opt/holoio-bench/holowire_registry.py`;
  our deployed hash was re-checked and matched `scripts/holowire_registry.py` at verification time.
  The current cwd script is rebased onto the latest live version including other workers' changes.

## Files added / changed

- `scripts/holowire_registry.py` — rebased onto latest live registry + K04 implementation:
  - `_stake_tier_config()` (env-overridable store/config/rate paths, config normalization)
  - `_cairn_key_is_staked()` + `_spl_token_balance()` + base58 encode (configured staked keys OR live SPL balance >= bond_min_raw; cached; RPC failure fails safe to anonymous)
  - token-bucket (staked 60/min, refill 1/s) + fixed-window (anonymous 2/1800s) per-signer-key limiter with persistence and `X-Holoio-Rate-*`/`Retry-After` headers
  - `_cairns_submit` returns `(code, body, headers)`, 429 `rate_limited` on exceed, duplicate re-post does not consume quota, `_CAIRNS_STORE_LOCK` prevents lost posts under concurrent submits
  - `_cairn_policy()` exposes `stake_tier` + `rate_limits` (keeps CA3-compatible `token=HOLOIO`, `no_pow=true`)
  - `_send()` accepts extra headers; OpenAPI summaries updated
- `/etc/holowire/stake_tier.json` (live config, outside cwd) — stake tier enabled with WIRE interim bond + configured verifier keys + rate limits
- `tests/test_k04_cairn_stake_tier.py` — 12 unit/HTTP/mock-RPC tests (temp dirs, no live side effects)
- `scripts/k04_live_verify.py` — reproducible live verifier (writes `results/k04_cairn_stake_tier_live.json`)
- `scripts/k04_wire_mint_probe.py` — supporting live WIRE SPL mint supply probe (`results/k04_wire_mint_probe.json`)
- `scripts/conformance_ca5_verifier_flow.py` — retract posted by fresh challenger key so CA5 respects the live 2/30min anonymous public limit (SPEC §13 anyone can retract)
- `docs/CAIRN_TIER.md` — spec mapping, live endpoint, tier resolution, evidence, limitations
- `docs/LIVE_GRAPH.md` — appended live cairn policy/stake tier section
- `docs/HOLOIO1_PUBKEY.json` — fetched from GitHub main (was absent in worker cwd) to verify signed live responses in CA3/CA5 scripts
- `swarm/holo_cairn.py`, `swarm/graph_settings.py` — fetched from GitHub main raw (absent in worker cwd) so local tests/conformance import `swarm.holo_cairn`
- `results/k04_cairn_stake_tier_live.json` — live verification evidence (19/19 checks true)
- `results/k04_wire_mint_probe.json` — live WIRE mint supply evidence (live_verified=true)
- `results/k04_unit_tests.txt` — local test run output (12 + 4 tests OK)
- `results/ca3_cairn_policy_conformance.json` — live CA3 result (6/6 checks true)
- `results/ca5_verifier_flow_conformance.json` — live CA5 result (9/9 checks true)
- `RESULT.md` — this file

## Commands run (key)

```bash
# live probes before change
curl -s https://rpc.holosol.xyz/holoio/v1/cairns/policy
curl -s https://rpc.holosol.xyz/holoio/v1/cairns/verifiers
curl -s https://rpc.holosol.xyz/holoio/v1/cairns/state

# local tests (shared venv)
/root/holoio/.venv/bin/python -m unittest tests.test_k04_cairn_stake_tier -v   # 12 tests OK
/root/holoio/.venv/bin/python -m unittest tests.test_holo_cairn -v            # 4 tests OK
/root/holoio/.venv/bin/python -m unittest tests.test_k04_cairn_stake_tier -v > results/k04_unit_tests.txt 2>&1

# deploy (rebased onto current /opt script with concurrent-change check; compile check; systemd restart)
python3 /tmp/k04_rebase.py /tmp/k04_src.py scripts/holowire_registry.py
python3 -m py_compile /opt/holoio-bench/holowire_registry.py
systemctl restart holowire-registry && systemctl is-active holowire-registry

# live verification
/root/holoio/.venv/bin/python scripts/k04_live_verify.py        # 19/19 checks true, post_count_delta=6
/root/holoio/.venv/bin/python scripts/conformance_ca3_cairn_policy.py   # 6/6 true
/root/holoio/.venv/bin/python scripts/conformance_ca5_verifier_flow.py  # 9/9 true
/root/holoio/.venv/bin/python scripts/k04_wire_mint_probe.py    # supply 964187555.052721 WIRE

# supporting WIRE SPL balance read used by stake tier
curl -s -X POST https://api.mainnet-beta.solana.com -H 'content-type: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"getTokenAccountsByOwner","params":["<key-b58>",{"mint":"CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump"},{"encoding":"jsonParsed"}]}'
```

## Test / check counts

- Local unit + HTTP + mock SPL RPC tests: **12 passed, 0 failed** (`tests/test_k04_cairn_stake_tier.py`)
- Local holo_cairn tests: **4 passed, 0 failed** (`tests/test_holo_cairn.py`)
- Live K04 verification script: **19/19 checks true** (`results/k04_cairn_stake_tier_live.json`)
- Live CA3 conformance: **6/6 checks true**
- Live CA5 conformance: **9/9 checks true**
- Live WIRE mint supply probe: **live_verified=true**, amount `964187555.052721` (6 decimals, slot 482746397)

## Exact evidence paths

- `results/k04_cairn_stake_tier_live.json`
  - anonymous probe: statuses `[200, 200, 429]`, stored delta `2`, third body `error=rate_limited`, `tier=anonymous`, `retry_after>0`
  - staked probe: 4/4 `200`, `tier=staked`, `limit=60`, `window_s=60`, remaining `[59, 57, 56, 58]` (sorted `[56, 57, 58, 59]`), stored delta `4`
  - duplicate after quota: `200 duplicate=true` (not 429)
  - stake check for unknown key: `bond_asset=WIRE`, `bond_mint=CafNJDCE…pump`, `bond_balance_raw=0`, `stake_source=onchain_spl_balance_below_min`
  - policy: `stake_tier.enabled=true`, signed `x-holo-receipt` present
- `results/k04_wire_mint_probe.json`
- `results/k04_unit_tests.txt`
- `results/ca3_cairn_policy_conformance.json`
- `results/ca5_verifier_flow_conformance.json`
- `docs/CAIRN_TIER.md`

## Live vs local/sim distinction

- **Live deployed and verified**: `/opt/holoio-bench/holowire_registry.py` deployed via systemd restart on lt-1;
  public `https://rpc.holosol.xyz/holoio/v1/cairns/policy` and `POST /holoio/v1/cairns` proven with real signed
  HTTP requests; live CA3/CA5 conformance; live WIRE mint/SPL balance RPC reads. `live_deployed=true`.
- **Local only**: 12 unit/HTTP/mock-RPC tests run against temp store/config files; mock RPC validates the
  WIRE balance >= min -> staked path without any live token transfer. No live wallet spends or token transfers
  were made; no fake results.

## Remaining gap / limitations

1. HOLOIO coin not launched (`SPEC §18.3` pump.fun launch not done), so the spec's HOLOIO stake floor cannot
   be enforced. Live stake tier uses configured operator verifier keys + live on-chain **WIRE** SPL balance
   as an explicit interim bond asset (`stake_tier.bond_asset=WIRE`, `token=HOLOIO` kept for interface/CA3).
2. No outside/third-party staked key has posted live yet. The two configured staked keys are the operator
   verifier pool keys (`holoio-ca5-verifier-1/2`, `/etc/holowire/verifiers.json` still says
   `stake_status: pending_coin_launch`).
3. The permissionless on-chain WIRE path is verified by unit test with a mock RPC (balance >= min -> staked)
   and exercised live for an unfunded key (0 balance -> anonymous); no funded outside WIRE-holding cairn key
   was available to post live.
4. Rate-limit state is per-process + `/var/lib/holowire/cairn_rate_limits.json` on lt-1; chi-1 replica
   was not updated/verified (public `rpc.holosol.xyz` resolved to lt-1 at probe time).
5. Multiple gap workers concurrently overwrite `/opt/holoio-bench/holowire_registry.py`; if another worker
   deploys after this run without rebasing on our version, K04 live enforcement can be reverted. Re-check
   `/opt` hash (`140bfd7f8edb9dc047e058ae693151fbe5fde288b0a751b02e9e47cbce639611`) or rerun
   `scripts/k04_live_verify.py` after integration.
