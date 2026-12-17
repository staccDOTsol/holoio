# K07 RESULT — pump.fun launch verification

- **Item:** K07 (§18) — pump.fun launch: fixed 1B supply mint/freeze revoked, zero dev buy, vault PDA creator fees/crank, buys <=1% pool depth, cold-start USDC escrow
- **Proposed status:** **partial**
- **Justification:** The live HoloWire (WIRE) pump.fun launch is real and independently re-verified on Solana for fixed 1B initial supply, revoked mint/freeze/metadata authorities, finalized pump.fun `CreateV2` launch, ~90/10 creator-fee routing to the configured vault address, and two finalized buy-and-burn transactions whose buys were under 1% of pre-trade pool depth. However, three explicit K07 requirements fail or are unevidenced on-chain: (1) **zero dev buy is false** — the create transaction gave creator `C3vH5…` `3,520,918.746848` WIRE for `0.103816253` SOL; (2) **the vault is not a PDA** — `iyS2…` signs transactions and is a locally held keypair address; (3) **cold-start USDC escrow is not evidenced/funded**. In addition, the live coin is named HoloWire (WIRE), not HOLOIO ($HOLOIO), and the live payment split is 20/15/50/15 rather than SPEC §18.2 φ=20% to verified work. Mixed verified passes + hard live failures ⇒ partial (strictly cannot pass; not pure miss because much of the launch rail is live and verified).

## Live evidence (independently verified from public Solana RPC)

Evidence JSON: `results/k07_live_verify.json` (9/14 checks passed; failed checks: `zero_dev_buy_in_create_tx`, `vault_is_program_pda`, `cold_start_usdc_escrow_funded`, `spec_coin_name_matches_live`, `live_payment_split_matches_spec_phi`).

- Mint `CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump`: Token-2022, name `HoloWire`, symbol `WIRE`, decimals 6, supply `964187555.052721` WIRE (`<= 1B`), `mintAuthority=null`, `freezeAuthority=null`, metadata `updateAuthority=null`.
- Creation tx `2xqDBVQVknsDUf24sewch6GEQJMXnz84jSBMkVvf1ve621TzjYRSw9dbeCJwsyXGZfPckZcyfTqNvkuHGkALFMgV` (slot 482473328, finalized, no err): pump.fun `Instruction: CreateV2`; initial raw split `3,520,918,746,848` (dev) + `996,479,081,253,152` (bonding curve) = `1,000,000,000,000,000` (1B). **Dev buy is non-zero**: creator ATA `yTcwWVsTFZhN11jkxVxAuqMzjzRQF1chjDC5UuMR5pv` received `3,520,918.746848` WIRE (0.3520918746848% of supply); creator SOL delta `-103,816,253` lamports.
- Creator fee distribution tx `4K9TgN1LhRGEzs5YE7wke4konMS6nJfMoUnHb7mFzksiMizXLEwsbWxfBsW3RdwQDdh9sX51Q9QxiVhV8sF5jq8f` (slot 482481414, finalized): logs `SweepCreatorFee` + `DistributeCreatorFees`; vault `iyS2ASZVYvW1FUBsuzbNeAmzCpxQXCavmGFBHL9zPxD` received `15.568716433` SOL, creator received `1.729840883` SOL = `90.0000858% / 9.9999142%` (matches configured 9000/1000 bps).
- Vault PDA proof: `iyS2…` is a transaction signer at account index 0 in `4b8a28CDtMcq1W8fAf1nKu8eH299E2E7ZL4tP52mqkh1NPudyRJCHy9M9QrnV6bfyCWpRmm7bzh2NUxZpCoR1FxN`; a PDA cannot sign. `docs/VAULT.json` confirms local key storage.
- Burns from `results/burn_crank_log.json` (2 live, 2 dry-run simulated):
  - `5B8cx…` / `ZRA9g…`: bought & burned `117,562.312053` WIRE; pre-trade pool depth `328,369,929.118039` WIRE; `0.03580%` of pool depth; finalized; Token-2022 parsed `burn` instruction amount/authority/mint/account match vault ATA delta.
  - `4oPzJ…` / `2YpSr…`: bought & burned `196,432.051637` WIRE; pre-trade pool depth `380,231,716.533679` WIRE; `0.05166%` of pool depth; finalized; Token-2022 parsed `burn` matches vault ATA delta.
  - Total verified burned `313,994.36369` WIRE.
- Cold-start USDC escrow: no published escrow address/funding tx in live payment index (`escrow_fields=[]`) or repo docs; vault has no USDC ATA; creator USDC ATA `CU9hzhQeV4KeaHi3LNHcpD5WPJk4HLGkspKMyz5fEVXA` balance 0. Status `not_evidenced_unfunded` (SPEC allows no bounty when unfunded, but K07 escrow not evidenced).
- Payment index `https://rpc.holosol.xyz/holoio/v1/payments/index`: `split_bps = {buy_and_burn:2000, verified_work:1500, experts_lineage:5000, operator_treasury:1500}`, `creator_fee_split 9000/1000`, `burn_cap_window_pct_pool_depth: 1.0`.
- DexScreener shows live PumpSwap/pump.fun/Meteora pairs for the mint (checked during verification).

## Files added/changed in this worker

Fetched from `https://raw.githubusercontent.com/staccDOTsol/holoio/main/` because missing from this worker copy:
- `swarm/coin_spec.py` — copied, then added pure `cap_buy_to_pool_depth(...)` helper.
- `swarm/burn_crank.py` — copied, then patched to enforce the 1% pool-depth cap in code: DexScreener pool-depth read (or `--pool-depth-wire`), `--max-pool-pct` default 0.01, cap-clipped SOL spend, `max_out_raw` passed to Jupiter quote/swap with re-quote/refusal, refuse uncapped buys when no depth/price, log `requested_sol`/`amount_sol`/`pool_depth_cap`.
- `docs/TOKEN_BRAND.md` — live token brand reference copy.
- `docs/VAULT.json` — vault config reference copy (status line is stale; on-chain vault now holds WIRE/SOL).
- `results/burn_crank_log.json` — live burn log evidence copy used by verifier.

Added:
- `scripts/k07_live_verify.py` — reproducible public-RPC/payment-index/DexScreener verification; writes `results/k07_live_verify.json`.
- `results/k07_live_verify.json` — generated live evidence.
- `docs/K07_TOKEN_LAUNCH_STATUS.md` — full K07 findings, mismatches, remaining gaps.
- `tests/test_k07_live_verify.py` — 11 offline tests (cap helper + honest live evidence assertions + burn crank static enforcement check).
- `results/coin_sim.json` — generated by existing local `scripts/coin_sim.py` (26/26 local simulation checks; local/sim only).
- `RESULT.md` — this file.

## Commands run

```bash
cd /root/holoio-swarm/workers/gap_k07
/root/holoio/.venv/bin/python scripts/k07_live_verify.py
/root/holoio/.venv/bin/python scripts/coin_sim.py
/root/holoio/.venv/bin/python -m unittest tests.test_k07_live_verify -v
/root/holoio/.venv/bin/python -m unittest tests.test_coin_spec -v
/root/holoio/.venv/bin/python -m py_compile scripts/k07_live_verify.py swarm/coin_spec.py swarm/burn_crank.py tests/test_k07_live_verify.py
```

## Test counts

- `tests.test_k07_live_verify`: **11/11 passed**.
- `tests.test_coin_spec`: **48/48 passed** (after generating `results/coin_sim.json`).
- Combined run: **59/59 passed**.
- `py_compile`: OK.
- Live verifier run: **9/14 checks passed**, 5 honestly failed as listed above.

## Live vs local/sim distinction

- **Live verified (read-only):** Solana mint account/authorities/supply, creation tx, creator-fee distribution tx, vault signer proof, two burn-log buy/burn tx pairs and pool depths, DexScreener pairs, holosol payment index. No transactions were signed or sent.
- **Local/code only:** `swarm/burn_crank.py` cap-enforcement patch and `swarm/coin_spec.py` helper are in this worker cwd, **not deployed** to the live crank host. `results/coin_sim.json` is local simulation. Dry-run burn-log entries remain simulated and are not counted as burns.
- **Not changed live:** no live token relaunch, no vault migration to a PDA, no USDC escrow funding, no spec amendment applied to live system.

## Remaining gap / exact blocker

1. **Zero dev buy already failed on the live create tx** (creator received `3,520,918.746848` WIRE). Cannot be retroactively fixed; requires either recording the live rail as a launch deviation/spec amendment or a new relaunch with truly zero initial buy.
2. **Vault PDA not implemented**: creator fees are routed ~90% to a locally held keypair address, not a program PDA; requires a new on-chain program/vault architecture or launch-time PDA creator route.
3. **Cold-start USDC escrow** has no published address/funding tx and is unfunded in known accounts; requires an operator-funded launch-batch USDC escrow tx (or an explicit decision to ship unfunded/no bounty).
4. **Naming**: SPEC says HOLOIO ($HOLOIO), live mint is HoloWire (WIRE); needs spec/product reconciliation.
5. **Payment split**: live 20/15/50/15 (v0.51) vs SPEC §18.2 φ=20% to verified work; needs spec/doc alignment.
6. The patched cap enforcement must be deployed on the actual crank host before future live burns are guaranteed capped by code (historical observed buys were under cap).
