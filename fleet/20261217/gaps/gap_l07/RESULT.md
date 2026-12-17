# RESULT — gap_l07

- **Item:** L07 — Router 2.9 decentralized bribe-resistant routing implemented live
- **Proposed status:** **partial** (maximally advanced; not pass)
- **Justification:** The live production route-trace path is now public and independently verifiable: a public trace lookup returns a `holoio/router-trace/1` record with a signed `hr1.holo-gw` receipt; all 16 CBOR leaves, the Merkle root (`7118e72c…`), leaf0 proof, `router_wan` trace hash and beacon audit ticket/recomputed match, and the beacon slot blockhash matched two independent Solana RPC witnesses. Local 2.9 code passes 110 tests and all simulation checks (100 bribed + 100 honest seeds, 23/23 v09 checks, 17/18 v8 2.9 clauses with the one failure being obsolete v0.8 spec wording). However, **no live staked VRF-assigned verifier network, no live open challenge/retract/slash endpoint (probes 404), and no on-chain bond/slash** exist; the live audit seed also uses the current finalized blockhash fetched during the request rather than the 2.9.7 `anchor_slot + D` beacon over an anchored batch. So L07 cannot honestly be marked pass.

## Files added / changed

Added in this worker cwd:
- `scripts/l07_live_trace_verifier_conformance.py` — live public-endpoint + Solana RPC verification and local staked-verifier exercise.
- `tests/test_l07_live_trace_conformance.py` — offline recomputation/tamper tests over captured live record.
- `docs/L07_EVIDENCE.md` — evidence writeup and honest boundaries.
- `results/l07_live_trace_record.json` — raw live trace record fetched from production endpoint.
- `results/l07_live_trace_verifier_conformance.json` — 13/13 live checks, 4/4 local/sim checks.
- `results/bribe_sim.json`, `results/v09_sim.json`, `results/global_hop_trace_sim.json`, `results/spec_v8_conformance.json` — generated simulation/conformance outputs.
- `swarm/*.py` (39 files) and `conformance/*.py` (4 files) fetched from `https://raw.githubusercontent.com/staccDOTsol/holoio/main/...` because the worker snapshot lacked those packages required by the existing tests/scripts.

## Commands run

```bash
# Fetch absent upstream modules (allowed by task note) then run evidence
/root/holoio/.venv/bin/python scripts/bribe_sim.py
/root/holoio/.venv/bin/python scripts/v09_sim.py
/root/holoio/.venv/bin/python scripts/global_hop_trace_sim.py
/root/holoio/.venv/bin/python tests/test_spec_v8_conformance.py
/root/holoio/.venv/bin/python scripts/l07_live_trace_verifier_conformance.py
/root/holoio/.venv/bin/python -m unittest \
  tests.test_bribe_router tests.test_bribe_v09 tests.test_global_hop_trace \
  tests.test_router_wan tests.test_l07_live_trace_conformance
```

## Counts / test results

- Unit tests: **110 tests OK** (`105` existing bribe/router/global_hop/router_wan + `5` new offline live-record tests).
- `scripts/l07_live_trace_verifier_conformance.py`: **13/13 live checks true**, **4/4 local/sim checks true**.
- `scripts/bribe_sim.py`: **all_checks_true**; bribed 100 seeds caught/slashed 100/100 (mean catches 9.99 vs expected 10.0); honest 100 seeds 0 slashes.
- `scripts/v09_sim.py`: **23/23 checks true** (2.9.7–2.9.13 mechanics, 100-seed catch-time distribution, honest zero-slash).
- `scripts/global_hop_trace_sim.py`: **all_checks true** (global hop, CBOR Merkle root, receipt root-only, audit leaf proof, sublinear intake).
- `tests/test_spec_v8_conformance.py`: **45/48**, **2.9: 17/18**; only failure is the missing verbatim v0.8 "Open parameters" sentence in the current v0.53 `SPEC.md`, not a code failure.

## Exact evidence paths

- `results/l07_live_trace_verifier_conformance.json`
- `results/l07_live_trace_record.json`
- `docs/L07_EVIDENCE.md`
- `results/bribe_sim.json`
- `results/v09_sim.json`
- `results/global_hop_trace_sim.json`
- `results/spec_v8_conformance.json`

## Live vs local/sim distinction

**Live-verified (public endpoints + Solana mainnet):**
- `GET https://rpc.holosol.xyz/holoio/v1/pubkey` HTTP 200, self-signed `hr1` Ed25519 receipt/body match.
- Pubkey/model_sha/endpoint match the Solana memo pin tx `4PQxcE6wf…` (read via Solana RPC; `solana-rpc.publicnode.com` returned the memo; `api.mainnet-beta.solana.com` timed out on `getTransaction` in this run).
- `GET https://rpc.holosol.xyz/holoio/v1/route/traces/7118e72c…` HTTP 200, signed `hr1` receipt body commitment.
- Independent recomputation from live record: 16 CBOR leaves, Merkle root, leaf0 proof, router trace hash, weights/consistency/replay, beacon seed/ticket/audited.
- Beacon slot `482702038` blockhash verified from **two** Solana RPCs (`api.mainnet-beta.solana.com`, `solana-rpc.publicnode.com`).
- Public probes for challenge/audits/verifiers/stake/slash endpoints returned 404.

**Local/sim only (never claimed live):**
- Stake-weighted verifier conflict graph exclusion, committee-VRF beacon envelope around the real Solana slot hash, deterministic verifier draw, stake ledger slash/trust drop.
- All 2.9.1–2.9.13 bribe router / v09 unit & simulation checks.

## Remaining gap

1. No live staked VRF-assigned verifier network and no external/non-operator verifier keys; only first-party `holo-gw`/Stacc keys.
2. No live open challenge/retract endpoint found; no on-chain bond or slash exercised on Solana.
3. Live trace audit seed uses latest finalized blockhash fetched during the request, not spec 2.9.7 `anchor_slot + D` beacon over an anchored cairn batch.
4. Live trace record lacks manifest snapshot/prompt embeddings needed to reroute from scratch; public recomputation verifies commitments/weights/trace hash/audit selection only.
5. Live `live_deployed` for decentralized bribe-resistant enforcement remains **false**; the live portion is trace-root publication + signed lookup + beacon audit selection, not a decentralized slashing network.
