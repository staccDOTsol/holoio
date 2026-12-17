# RESULT — gap_pt3 (PT3)

- **Item:** PT3 (SPEC section 6) — “Spot checks: VRF-selected sample replayed by VRF-assigned staked verifier; mismatch slashes”
- **Proposed status:** **partial** (live evidence substantially advanced; exact remaining blocker is external/coin-program, not a code gap)
- **Justification:** Live spot-check audits now fire on a VRF-selected sample of fresh live receipts using a finalized Solana slot hash + committee-VRF beacon, are replayed on the real local HoloIO-1 reference kernel, are cryptographically assigned to distinct staked verifier keys via the conflict graph, and have signed per-audit attestations. Two audit tasks were also posted live to the holo/cairn/1 relay and verified via live `f_assign` assigned verifier keys. However the verifier keys/stake are local stand-ins (not an independent outside party and not on-chain stake), and no live stake/token slash exists. The live configured verifier pool is two conformance keys whose seeds are public in the repo, so it cannot satisfy “outside verifier”. Therefore PT3 cannot honestly flip to pass until a third-party staked verifier exists and the HOLOIO stake/slash program is live.

## Files changed / added

- `scripts/live_verifier_spotcheck.py` — new reproducible live pipeline (live receipt collection, finalized Solana slot-hash + committee-VRF beacon, deterministic audit draw, real NumpyByteLlama reference replay, conflict-graph staked verifier assignment, signed attestations, live holo/cairn/1 audit task posting, local fault-injection retract/slash negative controls, live endpoint blocker probes).
- `tests/test_live_verifier_spotcheck.py` — 12 unit/integration tests including validation of the generated live evidence file and secret-leak scan.
- `results/live_verifier_spotcheck.json` — generated live evidence (14/14 live audits pass, 2 live cairn audit tasks verified, local fault-injection checks pass).
- `docs/PT3_VERIFIER_SPOTCHECK.md` — methodology, live/local distinction, reproduction commands, remaining blockers.
- Fetched from upstream `github.com/staccDOTsol/holoio` main because absent in worker template: `swarm/__init__.py`, `swarm/spotcheck.py`, `swarm/bribe_v09.py`, `swarm/real_receipt.py`, `swarm/holo_cairn.py`, `swarm/cairn.py`, `swarm/receipt.py`, `swarm/bribe_router.py`, `swarm/consensus.py`, `docs/HOLOIO1_PUBKEY.json`, `docs/LIVE_GRAPH.md`, `docs/CA5_VERIFIER_FLOW.md`, `docs/CA5_VERIFIERS.json`, `scripts/conformance_ca5_verifier_flow.py`. Only `swarm/bribe_v09.py`, `swarm/holo_cairn.py` and the two `docs` JSON files are required by the new script/tests.

## Commands run

```bash
cd /root/holoio-swarm/workers/gap_pt3
OPENBLAS_NUM_THREADS=1 /root/holoio/.venv/bin/python -m unittest tests.test_live_verifier_spotcheck -v
OPENBLAS_NUM_THREADS=1 /root/holoio/.venv/bin/python -m unittest tests.test_bribe_v09 -v
/root/holoio/.venv/bin/python scripts/live_verifier_spotcheck.py \
  --run-receipts 120 --gateway-receipts 300 --post-audits 2 \
  --out results/live_verifier_spotcheck.json
```

## Test counts / outputs

- `tests.test_live_verifier_spotcheck`: **12/12 OK** (includes live-evidence consistency + no-seed-leak checks).
- `tests.test_bribe_v09` (upstream foundational tests): **32/32 OK**.
- Live pipeline run: `all_checks_true=true`, **14/14 live audits passed**:
  - **12/12** `holoio-1-exec` live receipts VRF-selected at `p_audit=0.10`, replayed byte-exact on real `NumpyByteLlama` (`model.safetensors` sha256 `4cad764072a70523573cc0e312b7be039fb86ebbe98624ae59b049de2b5f5b9f`, matching live `/holoio/v1/pubkey`).
  - **2/2** gateway root receipts VRF-selected at `p_audit=0.01`, Ed25519 + live refetch body commitment verified.
  - **14/14** valid verifier attestation signatures; **14/14** assignments to eligible non-owner staked verifiers (local stake ledger: verifier-a stake 150 drew 10, verifier-b stake 100 drew 4; same-owner verifier excluded).
  - Beacon: live Solana finalized `anchor_slot=482742515`, `target_slot=482742547` (`D=32`), slot hash `178d68911e9e8558f28d33629c744d5dfedbf94aa36b4ebcd289226a2154093c`, committee VRF status `committee` (t=3/n=5), seed `634bc227f0e419865fe997370c93c071616122bddf63c1ecd82f778758572219`.
  - Live cairn audit tasks: **2 posted and 2 verified** (`verified_unconfirmed`, trust_moved=true) by live `f_assign` assigned verifier from the configured conformance pool:
    - task `371e4dc70048f9ac787c26e8253ec960e38850366bae086d3ca954b26274e11b` (assigned `c11e8146…b6af`), GET `/holoio/v1/cairns?task=…` confirmed count=3 (claim/result/verify).
    - task `d4d4e75dac77051cb9f374ba1263513ffa739679290386344784cc6cb2ddd193` (assigned `161e6572…a429`), GET confirmed count=3.
  - Local fault-injection negative control: output mismatch detected, Merkle leaf inclusion valid, 1 supporter does not slash, k=2 uphold retract, node stake 100→0, covering verifier 150→75, honest verifier untouched, router-trace mismatch slashable on pinned kernel while honest trace passes.
  - Live endpoint probes: `/holoio/v1/cairns/verifiers`, `/cairns/policy`, `/cairns/state` 200; `/holoio/v1/stake`, `/stakes`, `/challenge`, `/retract`, `/spotcheck`, `/audit`, `/verify` all **404**; live policy `stake_tier.enabled=false`.

## Exact evidence paths

- `results/live_verifier_spotcheck.json` (primary live evidence, 159 KB)
- `docs/PT3_VERIFIER_SPOTCHECK.md`
- `tests/test_live_verifier_spotcheck.py`
- `scripts/live_verifier_spotcheck.py`

## Live vs local/sim distinction

- **Live actions:** collected 120 `rpc.holosol.xyz/holoio/v1/run` receipts + 300 `rpc.holosol.xyz/` receipts; verified pinned Ed25519 key against live `/holoio/v1/pubkey`; fetched live finalized Solana slot hashes at anchor/target slots; replayed 12 live HoloIO-1 receipts on the real local reference checkpoint; refetched live gateway root bodies; posted 2 real `holo/cairn/1` claim/result/verify task triples to `https://rpc.holosol.xyz/holoio/v1/cairns` and read them back; probed live endpoints.
- **Local/mock:** verifier keys, stakes, conflict-graph assignment stake ledger, committee VRF Shamir evaluation, local anchor batch Merkle inclusion over live receipt hashes, local fault-injection mismatch/slash negative control. None of these are on-chain or outside-party actions.

## Honest limitations / remaining gap

1. **No outside verifier:** all keys (verifier-a/b, same-owner, audit worker, fault keys) were generated by this run; the two live relay pool keys are configured conformance keys whose seeds are public in `docs/CA5_VERIFIERS.json`. `outside_human_verifier=false`, `outside_verifier=false`, `canonical=false`. This needs an actual independent third-party key/operator.
2. **No live stake / slash:** local `StakeLedger` only. No on-chain HOLOIO stake program, coin not launched, `stake_tier.enabled=false`; live stake/challenge/retract endpoints 404. Live cairn `retract_slash` entries are symbolic relay trust events, not token bond slashes (and none of the observed live retract events are from this run).
3. **Committee VRF is local:** threshold Shamir 3/5 over the live Solana slot hash, not an on-chain/decentralized VRF committee.
4. **Local anchor batch:** commit-before-audit Merkle batch over live receipt hashes is computed locally; no new Solana memo anchoring for this batch was submitted.
5. **First-party:** this run is still first-party evidence. It demonstrates the live selection/replay/assignment mechanics, not independent security.
