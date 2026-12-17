# gap_pt1 — PT1 RESULT

## Item
- **Spec item:** PT1 (section 6) — *x402 via PayAI; split by routed weight; royalties up lineage live*
- **Priority:** high
- **Proposed status:** **partial**
- **Justification:** Live public probes confirm the USDC x402 v2 rail and PayAI facilitator are live (`rpc.holosol.xyz`, `aichat.fyi`), and the live payment service has a real SQLite obligation ledger with live WIRE buy-and-burn proofs (726 obligations, 15 finalized burns, `burned_verified_usd=1.40026`). However, live `accepts[]` still contains **no HOLOIO/WIRE asset**, live obligations store only aggregate `experts_usd` with **no routed-weight or lineage-royalty breakdown**, there are **0 `x402_exact` obligations** and **0 outside x402 buyers**. This worker built and locally verified the missing live-x402-v2 → exact routed-weight + lineage split bridge and local service integration, but could not deploy it to production or produce an outside payer/settled WIRE payment.

## Files added / changed
Fetched from `https://raw.githubusercontent.com/staccDOTsol/holoio/main/swarm/...` at upstream commit `ca295e5` (absent from the worker template):
- `swarm/__init__.py` (identical upstream)
- `swarm/payments.py` (identical upstream) — deterministic integer split by routed weight + lineage royalties/caps/treasury
- `swarm/payment_plans.py` (identical upstream) — 20/15/50/15 economics, rails, plans, quote
- `swarm/x402_holoio.py` (identical upstream) — SPEC §18.7/§18.8 offline HOLOIO rail/agent economy
- `swarm/burn_crank.py`, `swarm/coin_spec.py` (identical upstream; supporting payment/burn definitions)

New / modified:
- **Added** `swarm/x402_split.py` — live x402 v2 challenge parser/validator + exact integer allocator: validates live `accepts[]`, selects Solana USDC (else Base USDC), applies live `split_bps` via largest-remainder, splits `experts_lineage` through `swarm.payments.split_payment` (routed weights → lineage royalties with chain cap → per-expert caps → treasury overflow), deterministic `allocationHash`/`receiptHash`.
- **Modified** `swarm/payment_service.py` and `scripts/payment_service.py` (kept identical) — synced to newer upstream burn-proof schema (`buy_tx`, `burned_raw`, `supply_before/after`, `recent_burns`, WIRE burn verification) and added optional routed/lineage allocation: `POST /obligations` accepts `x402_challenge`/`routed_weights`/`lineage`/`royalty_bps`, stores full plan in `payout_json`; added `POST /x402/allocate` (alias `/allocate`). Existing obligation states/burn-proof flow preserved.
- **Added** `tests/test_x402_split.py` — 19 tests (parser, selection, remainder conservation, routed/lineage exact expectations, chain cap, cap overflow, errors, deterministic hash, service + local HTTP round-trip).
- **Added** `scripts/pt1_live_probe.py` — read-only live probe (real 402 challenges, discovery, payment index/quote/obligations, PayAI `/supported` + docs, Solana WIRE mint, npm `@x402/svm@2.27.0` static Token-2022 check) + local allocation of the actual live rent 402 challenge.
- **Added** `scripts/pt1_local_split_service.py` — ephemeral local HTTP `payment_service` with temp SQLite consuming the real live 402 challenge, creating/fetching a routed/lineage obligation.
- **Added** `docs/PT1_X402_PAYAI_SPLIT.md` — live facts, code summary, blockers, reproduce commands.
- **Added evidence** `results/pt1_live_probe.json`, `results/pt1_local_split_service.json`, `results/payments_demo.json`, `results/x402_holoio_sim.json`.

## Commands run and results (Linux Cherry, `/root/holoio/.venv/bin/python`)
1. Unit tests (all relevant existing + new):
   ```bash
   /root/holoio/.venv/bin/python -m unittest \
     tests.test_swarm_payments tests.test_payment_plans tests.test_payment_service \
     tests.test_x402_holoio tests.test_x402_split -q
   # Ran 165 tests ... OK
   ```
   Per module: `test_swarm_payments` 83 OK, `test_payment_plans` 6 OK, `test_payment_service` 3 OK, `test_x402_holoio` 54 OK, `test_x402_split` 19 OK.
2. Existing payment/x402 simulations:
   ```bash
   /root/holoio/.venv/bin/python scripts/payments_demo.py --out results/payments_demo.json
   # all_checks_pass=True (17 checks); bad_receipt_in_training=False; royalty chain capped 850->800 bps
   /root/holoio/.venv/bin/python scripts/x402_holoio_sim.py --out results/x402_holoio_sim.json
   # all_checks=True (16/16)
   ```
3. Live probe (read-only, generated 2026-12-17T20:32:47Z):
   ```bash
   /root/holoio/.venv/bin/python scripts/pt1_live_probe.py --out results/pt1_live_probe.json
   # all_checks_true=True (27/27)
   ```
4. Local HTTP split-service demo on real live 402 challenge (temp SQLite, no live mutation):
   ```bash
   /root/holoio/.venv/bin/python scripts/pt1_local_split_service.py --out results/pt1_local_split_service.json
   # all_checks_true=True (9/9)
   ```

## Key evidence (paths)
- `results/pt1_live_probe.json` — 27/27 observed-fact checks; live discovery/402/PayAI/ledger/obligations/WIRE mint + local allocation of live 1,200,000 micro-USDC challenge.
- `results/pt1_local_split_service.json` — 9/9 checks; local HTTP `/x402/allocate`, `/obligations`, `/paid`, GET round-trip with exact payout plan.
- `results/payments_demo.json` — 17/17 local deterministic payment split/royalty/separation checks.
- `results/x402_holoio_sim.json` — 16/16 offline SPEC §18.7/§18.8 checks.
- `docs/PT1_X402_PAYAI_SPLIT.md` — full narrative and reproduce block.

## Live facts verified (2026-12-17)
- `https://rpc.holosol.xyz/.well-known/x402.json` and `https://aichat.fyi/.well-known/x402.json`: x402 v2, USDC exact accepts on Solana CAIP-2 `solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp` + Base `eip155:8453`; aichat 402 names PayAI (`facilitator.payai.network`, fee payer `CjNFTjv…`).
- Live 402s: POST `rpc.holosol.xyz/holoio/v1/compute/rent` day build (HTTP 402, 1,200,000 micro-USDC Solana + Base) and POST `aichat.fyi/api/x402/chat` (HTTP 402, `PAYMENT-REQUIRED` base64 header, 100 micro-USDC, PayAI Solana + Base).
- Live payment service `https://rpc.holosol.xyz/holoio/v1/payments`: service `holoio-payments/1`, split 20/15/50/15, WIRE token `CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump` status live, burn crank live, ledger 726 obligations / 0.14447 USD pending burn / 1.40026 USD verified burned / 726 rows across 724 `prepay_credits` + 2 `x402_upto` + 0 `x402_exact` + 0 `pay_with_holoio`; no routed/lineage fields. `live_status` explicitly says HoloIO-specific paid traffic/x402 settlement are not live yet.
- PayAI `/supported`: 38 kinds including v2 exact on Solana mainnet and Base; Solana signers `CjNFTjv…`, `2wKupL…`. PayAI Solana docs are tested only for native USDC on standard SPL (`Tokenkeg…`).
- WIRE mint: Token-2022 (`TokenzQd…`, `spl-token-2022`), decimals 6, no mint/freeze authority, extensions `metadataPointer` + `tokenMetadata` only.
- Static `@x402/svm@2.27.0` (npm tarball): imports `TOKEN_2022_PROGRAM_ADDRESS` and `parseTransferCheckedInstruction2022`, so Token-2022 transfer verification exists in the published facilitator client library — but no live settled WIRE payment was executed.

## Live vs local/sim distinction
- **Live (verified read-only, not deployed by this worker):** x402 v2 USDC 402 challenges on RPC/aichat; PayAI solana/base v2 capability; live payment index/obligations/burn ledger/buy-burn crank; WIRE Token-2022 mint state.
- **Local deterministic computation:** `swarm/x402_split.py` allocation of the actual live rent 402 challenge (route exp-a 7 / exp-b 3; lineage exp-b→exp-a→owner-root; royalties 600/250 bps capped 800) → buy_and_burn 240000, verified_work 180000, operator_treasury 180000, exp-a 420300, exp-b 165600, owner-root 14100, sum 1200000 (allocationHash `69346a79…`).
- **Local HTTP service (ephemeral 127.0.0.1, temp SQLite):** real live challenge POSTed to worker's `payment_service`, obligation stored with exact payout plan.
- **Simulation/offline:** `payments_demo.py`, `x402_holoio_sim.py`.
- **`live_deployed: false`** — no live service/endpoint was modified or deployed by this worker.

## Remaining gap / blockers
1. **Live deployment of routed-weight/lineage split** is still absent: production gateway/payment service must be updated to pass `routed_weights`/`lineage`/`royalty_bps` into obligations and use the payout plan. No production SSH/deploy keys or authorization exist in this worker environment.
2. **HOLOIO/WIRE remains absent from live `accepts[]`** (gated off by SPEC §18.7 until TWAP + outside verifiers bonded); live rails are USDC (Solana/Base/X Layer) and SOL.
3. **PayAI arbitrary SPL/Token-2022/WIRE settlement unconfirmed live**: static code supports Token-2022 `transferChecked` and WIRE has metadata-only extensions, but a funded buyer + merchant ATA + actual facilitator settle is required; fallback remains holo-gw self-settlement against the same receipt.
4. **Outside payers:** 0 outside x402 buyers and 0 live `x402_exact` obligations observed; payment remains demand only, never trust/routing/canonical.
