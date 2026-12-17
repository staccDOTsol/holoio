# RESULT — gap_io25 / IO25

- **Item id:** IO25
- **Section:** 20 Tool/agent
- **Title:** x402: HTTP 402 payment for every paid call via PayAI, Solana settlement
- **Priority:** high
- **Proposed status:** **partial** (advanced, not closed)

## Justification

Live read-only probes on 2026-12-17 confirm x402 v2 + PayAI + Solana USDC is live on the
RPC paid rail (`rpc.holosol.xyz/`, `holosol.xyz/rpc`) and on the 3 aichat x402 mirror routes
(`/api/x402/chat`, `/api/x402/messages`, `/api/x402/openrouter`). However **not every paid
call is x402 live today**:

1. `POST https://aichat.fyi/v1/chat/completions` and `POST /openrouter/v1/chat/completions`
   return HTTP 402 **prepaid-key-only** (`payment_required` JSON) with no `PAYMENT-REQUIRED`
   header and 0 `accepts`.
2. `POST https://aichat.fyi/api/build/run` returns HTTP 402
   `build_compute_requires_prepaid_key` with no x402 challenge.
3. `POST https://rpc.holosol.xyz/holoio/v1/compute/rent` for the native build offer returns
   `x402Version: 2` with `accepts: []` (empty rail).
4. PayAI advertises "Accept any SPL or Token-2022 token on Solana" and `/supported` lists
   Solana x402 v2 exact with feePayer, but no funded-wallet live settlement with an arbitrary
   SPL/Token-2022 mint was executed (`arbitrary_spl_mint_confirmed_by_live_settlement=false`).
5. 0 outside x402 buyers remains unchanged (demand gap, not fixable by code here).

I added a reference x402 gate that closes the mechanism locally (never emits empty accepts,
Solana USDC via PayAI first, validates `PAYMENT-SIGNATURE`, replay protection, opt-in labelled
arbitrary SPL mint), tested it end-to-end on a local HTTP server (16 tests + 20/20 local
checks), and produced a reproducible live probe. **I did not deploy to aichat.fyi or
rpc.holosol.xyz**, so `live_deployed=false` and the item stays partial.

## Files added / changed

Added:
- `holoio/x402_gate.py` — x402 v2 challenge builder (non-empty accepts, Solana USDC PayAI first, Base USDC second, opt-in labelled SPL/Token-2022 rail), `PayAIFacilitator` live `/verify` and `/settle` client, `X402Gate` with `PAYMENT-SIGNATURE`/`X-PAYMENT` parsing, replay ledger, demand-only payment record.
- `tests/test_x402_gate.py` — 16 unit/local-HTTP tests.
- `scripts/io25_x402_gate_local.py` — local `127.0.0.1` server evidence over 10 paid + 4 free routes, plus read-only PayAI capability checks.
- `scripts/io25_x402_live_probe.py` — live read-only probe of aichat.fyi, rpc.holosol.xyz, holosol.xyz/rpc, PayAI `/supported`, `/verify`, homepage claim, discovery sample.
- `docs/IO25_X402_PAYAI_SOLANA.md` — evidence table, local gate usage, exact live remaining gaps/fix locations.
- `results/io25_x402_gate_local.json` — local evidence (`20/20 checks`, `live_deployed=false`).
- `results/io25_x402_live_probe.json` — live probe (`19/19 observations`, `all_observations_true=true`, `live_deployed=false`, `every_paid_call_returns_x402_challenge_live=false`).
- `RESULT.md` — this file.

Changed:
- `docs/X402_COMPUTE_DISCOVERY.md` — appended IO25 correction: native compute rent 402 currently has `accepts: []`, contradicting the earlier "2 accepts" claim; points to the local gate/fix.

## Commands run

```bash
# unit + local HTTP tests
/root/holoio/.venv/bin/python -m unittest tests.test_x402_gate -v

# local reproducibility evidence (includes local HTTP server + read-only PayAI /supported,/verify)
/root/holoio/.venv/bin/python scripts/io25_x402_gate_local.py

# live read-only probe (aichat.fyi, rpc.holosol.xyz, holosol.xyz/rpc, PayAI)
/root/holoio/.venv/bin/python scripts/io25_x402_live_probe.py

# compile check
/root/holoio/.venv/bin/python -m py_compile holoio/x402_gate.py tests/test_x402_gate.py \
  scripts/io25_x402_gate_local.py scripts/io25_x402_live_probe.py
```

## Test / check counts

- `tests.test_x402_gate`: **16/16 OK** (includes local HTTP server end-to-end over all 10 paid routes, 4 free routes, valid payment, replay rejection, invalid payment, SPL mint opt-in labelling).
- `scripts/io25_x402_gate_local.py`: **20/20 checks true** (`all_checks_true=true`).
- `scripts/io25_x402_live_probe.py`: **19/19 observations true**; requirements:
  - `x402_v2_solana_primary_on_rpc=true`
  - `x402_v2_solana_primary_on_aichat_x402_mirrors=true`
  - `every_paid_call_returns_x402_challenge_live=false`
  - `payai_solana_v2_exact_supported=true`
  - `arbitrary_spl_mint_advertised_by_payai=true`
  - `arbitrary_spl_mint_confirmed_by_live_settlement=false`
- `py_compile`: OK.

## Exact evidence paths + sha256

- `results/io25_x402_live_probe.json` — `a1ddaa45a1eb46efd6cec34b5be865aa4534def3df8146e9a582c625d969b7a4`
- `results/io25_x402_gate_local.json` — `0e61ac2efafcd43a972c47cca77cec579a093e48eb03d4bf4c2fed930e3fe755`
- `holoio/x402_gate.py` — `f211b21f8c42eb44b3e655df61e89370362bc1217e7ccfc93b1c4d4838e6a0b4`
- `tests/test_x402_gate.py` — `79af025881243d4f3055a712fa0cd6831dc682229346618cceec7b8deffc327e`
- `scripts/io25_x402_gate_local.py` — `da3e48af85be3453c34a3c0e03a01e17fc5a1a4842ef323732ea4f010bfb561d`
- `scripts/io25_x402_live_probe.py` — `bda1feba6f329f73934f62464e8b4a79faebf0c6a0313ead141ac8509a727e71`
- `docs/IO25_X402_PAYAI_SOLANA.md` — `2e602153939b22fd486b2bf7c0da19d774650b4257cd429f1fa1c4e0858a592f`

Key live probe facts (status / PAYMENT-REQUIRED / x402Version / accepts / Solana PayAI):
- `rpc.holosol.xyz/` POST getSlot: 402 / yes / 2 / 3 / true (PayAI Solana USDC first).
- `holosol.xyz/rpc` POST getSlot: 402 / yes / 2 / 14 / Solana accept present (facilitator dynamic).
- `aichat.fyi/api/x402/{chat,messages,openrouter}`: all 402 / yes / 2 / 3 / true.
- `aichat.fyi/v1/chat/completions` + `/openrouter/v1/chat/completions`: 402 / no header / 0 accepts / prepaid key required (gap).
- `aichat.fyi/api/build/run`: 402 / no header / 0 accepts / `build_compute_requires_prepaid_key` (gap).
- `rpc.holosol.xyz/holoio/v1/compute/rent` native day build: 402 / `x402Version:2` / `accepts: []` / quote `holoio-build-isolate` $1.20 (gap).
- PayAI `/supported`: Solana x402 v2 exact present, feePayer `CjNFTjvBhbJJd2B5ePPMHRLx1ELZpa8dwQgGL727eKww`; `/verify` POST empty -> 400 `invalid_payment_requirements`; homepage claim "Accept any SPL or Token-2022 token on Solana..." found; 800-item Bazaar sample Solana accepts USDC-only.

## Remaining gap / blockers

- **Live deploy blocker:** patching Cloudflare Worker `aichat-edge` (standard `/v1/*` and `/api/build/run` 402 responses + `PAYMENT-SIGNATURE` verification) and `scripts/holowire_registry.py::_compute_rent_out` (populate `accepts` for native `operator_offer` from `price_micro_usdc` or return 503). These require deploy access to services outside this worker cwd; not done here.
- **Live settlement blocker:** a funded Solana wallet + arbitrary SPL/Token-2022 mint settlement through PayAI has not been executed; keep mint rail `unconfirmed_settlement` / off per SPEC 18.7.
- **Demand gap:** 0 outside x402 buyers remains (unchanged).
- `/v1/messages` and `/v1/responses` returned 503 `model_unavailable` before their payment gate, so prepaid-only behavior on those two exact paths is inferred from `/v1/chat/completions`, not directly observed.

## Live vs local/sim distinction

- **Live observed (read-only):** `scripts/io25_x402_live_probe.py` results above. No mutations, no payment signatures sent, no deployment.
- **Local/simulated:** `holoio/x402_gate.py` + `tests/test_x402_gate.py` + `scripts/io25_x402_gate_local.py` run on `127.0.0.1` with a deterministic mock facilitator (`MOCK_VALID*`) and a local replay ledger. `live_deployed=false` in both JSON artifacts. PayAI `/supported` and `/verify` checks are read-only observations of the third-party facilitator, not our deployment.
