# K12 — Other coin uses (SPEC §18.8)

- **Item**: K12 | section 18.8 | priority low
- **Proposed status**: **partial**
- **Justification**: All six §18.8 coin uses (expert bounties, agent wallets, eval-set bonds, personal-lane training, priority lane launch gate, relayer/checkpoint pay) now have complete deterministic local implementations, tests, and a reproducible evidence script. The live system still supports only mandatory buy-and-burn and the 20/15/50/15 fee split; live probes confirm WIRE token/payments index is live but all six §18.8 uses are not live, priority lane is OFF as specified (launch gate conditions all false), and the six logical K12 paths return HTTP 404. This is honest local advancement, not live deployment.

## Files changed / added (in `/root/holoio-swarm/workers/gap_k12`)

- `swarm/` — restored from sibling worker (`gap_f03`) to make repo scripts/tests runnable; key modules verified byte-identical to `github.com/staccDOTsol/holoio` main (`x402_holoio.py`, `payment_plans.py`, `coin_spec.py`, `payment_service.py`, `payments.py`, `agent_worker.py`) before edits.
- **Modified** `swarm/x402_holoio.py`
  - Added `quote_personal_training` + `PersonalLaneTrainingBook` (§18.8.4): private `user:<pubkey>` browser/node jobs, HOLOIO discounted TWAP quote, escrow/create/complete/cancel, 50/50 vault/burn completion with conservation, no USDC hop, no routing/trust effect.
  - Added `RelayerPayBook` (§18.8.6): per-window vault payouts for `anchor_relayer` / `checkpoint_publisher`, proof ref required, idempotent per (window, recipient, role), optional window cap, vault-insufficient reporting, no routing/trust effect.
  - Added `priority_lane_gate_status` / launch gate: priority lane **OFF by default** and enabled only when all three conditions hold (`holoio_x402_enabled`, `outside_verifiers_bonded`, `twap_7d_available`); updated `priority_lane_order` to keep baseline queue order when gated off and route unchanged in all cases.
  - Added `OTHER_USES_CATALOG` / `other_uses_catalog(live_deployed=False)` honest local-vs-live status; added `other_uses_wiring` to `PATCH_PROPOSAL` (`PROPOSED_NOT_APPLIED`).
  - Updated module docstring and `__all__`.
- **Modified** `tests/test_x402_holoio.py` — priority lane tests now assert default-off launch gate, partial gate stays off, full gate enables queue-only priority; route-purity test uses `enabled=True` explicitly.
- **Modified** `scripts/x402_holoio_sim.py` — priority lane check now verifies default-off, partial-gate-off, full-gate-on, queue-only change, override rejection.
- **Added** `tests/test_k12_coin_uses.py` — 16 tests covering all six uses, launch gate, personal-lane escrow/split/cancel, relayer window pay/dupes/proofs/cap/vault shortfall, and honest catalog/live flags.
- **Added** `scripts/k12_coin_uses_evidence.py` — runs local checks for all six uses + read-only live probes; writes `results/k12_coin_uses_evidence.json`.
- **Added** `docs/K12_COIN_USES.md` — mapping, invariants, live probe, commands, limitations/blockers.
- **Added/regenerated** `results/k12_coin_uses_evidence.json`, `results/x402_holoio_sim.json`, `results/coin_sim.json`, `results/payments_demo.json`.
- **Added** `RESULT.md` (this file).

## Commands run

```bash
cd /root/holoio-swarm/workers/gap_k12
# restore runnable swarm package and verify key files match github main
cp -a /root/holoio-swarm/workers/gap_f03/swarm/. swarm/
# byte-compare x402_holoio.py, payment_plans.py, coin_spec.py, payment_service.py, payments.py, agent_worker.py against raw.githubusercontent.com/staccDOTsol/holoio/main/swarm/... => all "same"

/root/holoio/.venv/bin/python -m unittest \
  tests.test_x402_holoio tests.test_k12_coin_uses tests.test_coin_spec \
  tests.test_payment_plans tests.test_payment_service tests.test_swarm_payments -v
/root/holoio/.venv/bin/python -m unittest tests.test_k12_coin_uses -v
/root/holoio/.venv/bin/python scripts/x402_holoio_sim.py --out results/x402_holoio_sim.json
/root/holoio/.venv/bin/python scripts/coin_sim.py
/root/holoio/.venv/bin/python scripts/payments_demo.py --out results/payments_demo.json
/root/holoio/.venv/bin/python scripts/k12_coin_uses_evidence.py
curl -sS https://rpc.holosol.xyz/holoio/v1/payments/index
curl -sS https://rpc.holosol.xyz/.well-known/x402
```

## Test counts

- Targeted suite (6 modules): **212 tests OK**, 0 skipped.
  - `tests.test_x402_holoio`: 56 tests (updated priority gate cases)
  - `tests.test_k12_coin_uses`: **16 tests** (new, all pass)
  - `tests.test_coin_spec`, `tests.test_payment_plans`, `tests.test_payment_service`, `tests.test_swarm_payments`: 140 tests, all pass
- `scripts/x402_holoio_sim.py`: **16/16 checks**, `all_checks=true`.
- `scripts/coin_sim.py`: **26/26 checks**, `all_checks=true`.
- `scripts/payments_demo.py`: **17 checks**, `all_checks_pass=true`.
- `scripts/k12_coin_uses_evidence.py`: local checks **7/7 all true**; live probe executed read-only.
- Note: a full `python -m unittest discover -s tests -p "test_*.py"` in this worker bundle ran 1020 tests with 14 failures / 35 errors referencing missing repo-root fixtures (e.g. `examples/sample_solana_idl.jsonl`, `docs/SPEC_REVIEW.md`, network-disabled tests). These are bundle/fixture issues unrelated to K12; targeted K12/payment/coin modules are green.

## Exact evidence paths

- `results/k12_coin_uses_evidence.json` — local 7/7 checks + live read-only snapshot (`live_deployed=false`, `local_simulation=true`).
- `results/x402_holoio_sim.json` — SPEC §18.7/§18.8 simulation 16/16.
- `results/coin_sim.json` — coin rules/spec 26/26.
- `results/payments_demo.json` — payment/demand separation scenario 17/17.
- `tests/test_k12_coin_uses.py`, `scripts/k12_coin_uses_evidence.py`, `docs/K12_COIN_USES.md`.

## Live evidence snapshot (from `results/k12_coin_uses_evidence.json`)

- `/holoio/v1/payments/index`: token `WIRE` (HoloWire, mint `CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump`) live; burn crank live; ledger obligations ~759, pending burn ~$1.94586, burned verified $1.40026, 10 recent burns.
- `live_status`: "HoloIO-specific checkout, paid traffic and x402 settlement are not live yet".
- `bonded_supply`: `staking_live=false`, `bonded_wire=0`, `status=not_applicable_no_staking`.
- `price.twap_7d_usd=null`, `twap_status=unavailable_pair_age_lt_7d`; spot source dexscreener.
- `outside_payers`: measured count 1, outside paid $6.00, caveat self-reported attribution.
- `/.well-known/x402` accepts asset names: `NOFLOWERS`, `SOL`, `USDC`, `USDt0`; WIRE/HOLOIO absent.
- Logical K12 paths all HTTP 404: `/holoio/v1/bounties`, `/holoio/v1/agent-wallets`, `/holoio/v1/eval-bonds`, `/holoio/v1/personal-training/quote`, `/holoio/v1/priority-lane/status`, `/holoio/v1/relayer-pay/status`.
- Live priority lane gate derived from live data: `active=false`, reason `launch_gate_off:holoio_x402_enabled,outside_verifiers_bonded,twap_7d_available`.

## Remaining gap

- None of the six §18.8 coin uses is live. There is no deployed on-chain program or live payment-service endpoint for: expert bounty escrow/release, agent voucher wallets, eval-set bond escrow/slash, personal-lane training escrow, relayer/checkpoint per-window payouts.
- Priority lane and HOLOIO x402 remain correctly OFF: live x402 accepts lack WIRE/HOLOIO, bonded supply is 0 with no staking program, and 7-day TWAP is unavailable.
- Live deployment is blocked on custody/keys and on-chain integration outside this worker cwd (vault key, WIRE Token-2022 settlement path, finalized anchor/checkpoint proof verifier, deployed rate schedule).

## Live vs local/sim distinction

- **Live**: WIRE token launch/payments index, mandatory buy-and-burn crank, 20/15/50/15 fee split, SQLite obligation ledger, Stripe checkout reuse, USDC/SOL x402 discovery.
- **Local/sim**: all six §18.8 uses in `swarm/x402_holoio.py` (including new personal-lane training and relayer/checkpoint pay, plus priority lane launch gate), their tests, and `scripts/k12_coin_uses_evidence.py` local checks. No live service was modified; no wallet key was used; no live write/POST was performed; `live_deployed=false`.
