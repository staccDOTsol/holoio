# RESULT — gap_or13 / OR13

## Item
- **OR13** — Organ: x402 through PayAI (SPEC_HOLOIO §20.1 / section 20)
- **Proposed status: partial** (unchanged from baseline, but maximally advanced with live reproducible evidence + a local code truthfulness fix)
- Priority: med. Worker: `gap_or13`. Probe date: 2026-12-17 UTC.

## Justification
**What passed / confirmed live (read-only probes, no funds spent):**
- PayAI is an active facilitator in live x402 v2 responses:
  - `rpc.holosol.xyz/.well-known/x402.json`: EVM chains (Base, Arbitrum, Polygon, Avalanche, BSC, Sei, X Layer) list `https://facilitator.payai.network`; 6 repeated samples show Solana USDC alternating between PayAI and `https://facilitator.kobaru.io`.
  - `aichat.fyi/api/x402/{chat,messages,openrouter}` unpaid POST -> HTTP 402 with `PAYMENT-REQUIRED` header; Solana mainnet USDC + Base mainnet USDC accepts name PayAI; X Layer USDt0 uses OKX. No HOLOIO/WIRE mint in accepts[].
- HoloIO/spec §18.7 offline rail model (`swarm/x402_holoio.py`, fetched from GitHub main) passes 54 unit tests and 16/16 simulation checks (quotes, 20% discount clamp, >15% manipulation guard, 50/50 vault/burn, stale quote refusal, demand-only separation, PayAI confirmation gate).

**What remains partial / blocked (confirmed live):**
1. **PayAI HOLOIO/WIRE SPL settlement unconfirmed / documented unsupported:** live WIRE mint `CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump` is Token-2022 (`owner TokenzQd...`, program `spl-token-2022`, decimals 6). PayAI docs only document Circle native USDC on the original SPL Token Program (`Tokenkeg...`), explicitly "not Token-2022"; `/supported` exposes no arbitrary-mint asset list and its Solana batch asset is USDC only. SPEC 18.7 fallback (holo-gw self-settles the same receipt) is not wired live.
2. **Not every HoloIO paid call goes through x402:** `aichat.fyi/v1/chat/completions` unpaid 402 is a prepaid-key JSON error with no x402 `PAYMENT-REQUIRED` challenge; prepaid keys are sold via Stripe card/USDC packs. `rpc.holosol.xyz/holoio/v1/compute/rent` returns HTTP 402 with `accepts: []` while claiming "USDC on Solana/Base/X Layer" (native `holoio-build-isolate` offer has no x402 accepts and bills prepaid credits). Exact/local HoloIO endpoints return 200 with `payment:null` receipts (free on default routes).
3. **Solana facilitator not exclusive/deterministic:** `rpc.holosol.xyz/.well-known/x402.json` load-balances Solana USDC between PayAI and Kobaru.
4. **Discovery gap on HoloIO site:** `holoio.app/.well-known/x402.json` and `/llms.txt` return SPA HTML (`text/html`), not JSON/plain text.
5. **No paid settlement or outside buyer verified:** probes are read-only (`spent_usd=0`); zero outside x402 buyers remains from context; cannot claim live_deployed or paid-x402 flow verified end-to-end.

## Files changed / added
- **Added** `scripts/or13_x402_payai_probe.py` — reproducible read-only live probe; writes `results/or13_x402_payai_live.json` (hashes + parsed facts + checks, no secrets, no payment signatures).
- **Added** `tests/test_or13_x402_payai.py` — 14 offline tests for probe parsers, token-program classification, PayAI docs/support analysis, and the compute-rent patch.
- **Added** `results/or13_x402_payai_live.json` — live evidence snapshot (schema `holoio/or13-x402-payai-probe/1`, `read_only=true`, `spent_usd=0`, `live_deployed=false`).
- **Added** `results/x402_holoio_sim.json` — offline §18.7 sim result (`all_checks=true`, 16/16).
- **Added** `results/or13_verification.txt` — command/test/hash transcript.
- **Added** `docs/OR13_X402_PAYAI.md` — evidence, gaps, reproduction, remediation.
- **Modified** `docs/X402_COMPUTE_DISCOVERY.md` — corrected rent challenge documentation and recorded OR13 live finding.
- **Modified** `scripts/holowire_registry.py` — synced to GitHub main (sha256 `4d29ad...` pre-patch) then patched `_compute_rent_out` so empty-accepts offers return `payment_rail: "prepaid_only"` with honest error/note instead of claiming USDC x402 accepts. Post-patch sha256 `0870e80b5a42bba7ed1cd173fee680a14e0550eb005259a903d815da75cb33f3`. **Not deployed live.**
- **Added (fetched from GitHub main, recorded hashes)** `swarm/x402_holoio.py` (sha256 `a7fe7c...`) and empty `swarm/__init__.py` so existing `tests/test_x402_holoio.py` and `scripts/x402_holoio_sim.py` could run.

## Commands run
```bash
/root/holoio/.venv/bin/python scripts/or13_x402_payai_probe.py --samples 6 --out results/or13_x402_payai_live.json
/root/holoio/.venv/bin/python -m unittest tests.test_or13_x402_payai -v
/root/holoio/.venv/bin/python -m unittest tests.test_x402_holoio -v
/root/holoio/.venv/bin/python scripts/x402_holoio_sim.py --out results/x402_holoio_sim.json
```
Read-only curl probes also sampled `rpc.holosol.xyz/.well-known/x402.json` 8x pre-run (observed alternating PayAI/Kobaru), `holoio.app` discovery endpoints, PayAI `/supported` + docs, and Solana mainnet `getAccountInfo` for WIRE.

## Test counts
- `tests.test_or13_x402_payai`: **14/14 pass** (offline).
- `tests.test_x402_holoio`: **54/54 pass** (offline sim).
- `scripts/x402_holoio_sim.py`: **16/16 checks true** (`all_checks=True`).
- Live probe: 14 summary checks reported in `results/or13_x402_payai_live.json` — 6 true (PayAI live in catalogs/challenge, WIRE is Token-2022, PayAI docs only native USDC SPL Token, no Solana asset whitelist) and 8 false (consistency, compute accepts, all-paid-calls-x402, aichat chat x402, HOLOIO/Token-2022 PayAI confirmation, holoio.app discovery).
- No paid transaction was signed/sent; no live deployment done.

## Exact evidence paths
- `results/or13_x402_payai_live.json`
- `results/x402_holoio_sim.json`
- `results/or13_verification.txt`
- `docs/OR13_X402_PAYAI.md`
- `docs/X402_COMPUTE_DISCOVERY.md`
- `scripts/or13_x402_payai_probe.py`
- `tests/test_or13_x402_payai.py`

## Live vs local/sim distinction
- **Live (read-only, verified once on 2026-12-17):** PayAI x402 facilitator references in `rpc.holosol.xyz` and `aichat.fyi` discovery/402 responses; aichat prepaid-only chat 402; compute/rent empty accepts defect; HoloIO default endpoints returning 200 with `payment:null`; WIRE mint on-chain Token-2022; PayAI `/supported` + docs; holoio.app HTML discovery responses.
- **Local code fix (not deployed):** `scripts/holowire_registry.py` `prepaid_only` truthfulness patch, verified only by offline unit tests.
- **Local/sim:** `swarm/x402_holoio.py` rail simulation + 54 tests + 16/16 sim checks; not live settlement.
- **Not verified:** actual x402 end-to-end payment settlement through PayAI, PayAI HOLOIO/WIRE Token-2022 settlement or holo-gw self-settlement, outside buyer usage.

## Remaining gap / exact blockers
- Confirm/handle arbitrary SPL + Token-2022 HOLOIO settlement: either PayAI confirms support (external party) or wire holo-gw self-settlement per SPEC 18.7.
- Route remaining paid surfaces onto x402 or explicitly mark them prepaid-only in live API (deploy the local compute-rent fix; add x402 challenge or documented prepaid-only gate to aichat `/v1/chat/completions`).
- Make Solana facilitator choice deterministic (PayAI-only or documented multi-facilitator) across edge backends.
- Serve real JSON/plain-text discovery on `holoio.app` (`/.well-known/x402.json`, `/llms.txt`).
- Obtain an outside/independent paid x402 call to replace operator self-run evidence.
