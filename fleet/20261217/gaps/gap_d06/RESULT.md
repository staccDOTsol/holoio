# RESULT — gap_d06 (D06, SPEC §15.6)

- **Item:** D06 | status: partial | priority: high | section: 15.6
- **Title:** No operator side: every role (gateway, anchorer, cairn relay, vault crank, verifier, auditor) permissionless; two RPC witnesses not both party; day-one only Stacc keys is fact not role
- **Proposed status:** **partial** (advanced with new live evidence; not pass)
- **live_deployed:** false (no deployment performed; live public endpoints probed and posted to)

## Justification

D06 is advanced, not closed. New live, reproducible evidence now shows:

1. **Permissionless cairn relay is live-proven with outside keys.** Fresh
   ephemeral Ed25519 keys (never configured on the server, not in `staked_keys`
   or `verifier_pool`) posted signed `holo/cairn/1` claim, result and verify
   cairns to `https://rpc.holosol.xyz/holoio/v1/cairns`; all returned HTTP 200
   `verified:true` with `post_hash == cairn_hash`, anonymous tier
   (`x-holoio-rate-tier: anonymous`, 2 posts/1800s). A tampered signed cairn was
   rejected HTTP 400 `verify_cairn failed`. Live state afterwards contains the
   probe task with both outside authors, `canonical:false`.
2. **Two RPC witnesses not both party now agree live.** Two independent
   non-Stacc Solana RPC providers (`publicnode`, `api.zan.top`) agree on slot,
   block time and memo bytes for the HoloIO-1 key pin memo, the manifest pin
   memo, and finality/blockTime of the live `/v1/models` hr1 receipt slot.
   The pinned key is read from chain and matches `/holoio/v1/pubkey`; the live
   receipt verifies under that key (signature + body sha).
3. **Gap still open and now precisely measured:** live `verifier_pool` is
   exactly two operator-configured keys (both in `stake_tier.staked_keys`), and
   the outside verify cairn was accepted by the relay but ignored
   (`verify_unassigned_ignored`, `trust_moved:false`). No outside verifier or
   auditor is live; no live outside anchorer tx or vault crank was executed;
   the 96 `self_run:false` `/v1/models` entries are NVIDIA/Nemotron
   registry/hfindex listings, all `canonical:false`, none receipt-verified
   independent serving nodes. Therefore partial, not pass.

## Files changed/added (in this worker cwd)

Added:
- `scripts/d06_no_operator_side.py` — live probe + honest role matrix generator
- `tests/test_d06_no_operator_side.py` — 5 unit tests (mocked helpers)
- `results/d06_no_operator_side.json` — live evidence (all 22 live checks true)
- `docs/D06_NO_OPERATOR_SIDE.md` — detailed evidence and limits
- `RESULT.md` — this file

Fetched from upstream `staccDOTsol/holoio@main` because absent in worker cwd
(read-only compatibility inputs, unmodified):
- `swarm/holo_cairn.py`
- `docs/HOLOIO1_PUBKEY.json`
- `docs/HOLOIO_MANIFEST_PIN.json`
- `docs/HOLOIO_MANIFEST.json`

No existing files were modified.

## Commands run

```bash
# probe live public endpoints and post fresh-key cairns
/root/holoio/.venv/bin/python scripts/d06_no_operator_side.py

# unit tests
/root/holoio/.venv/bin/python -m unittest tests.test_d06_no_operator_side -v
/root/holoio/.venv/bin/python -m unittest tests.test_holo_cairn -v
```

Also used ad-hoc `curl` probes to test candidate Solana RPC witnesses and live
endpoints (`/v1/models`, `/holoio/v1/cairns/{policy,verifiers,state,anchor}`,
`/holoio/v1/pubkey`, `/openapi.json`) and to fetch the upstream files above.

## Counts

- Live probe checks: **22/22 true** (`all_live_checks_true: true`, script exit 0)
- D06 subchecks: **2 true / 4 honestly false**:
  - `two_rpc_witnesses_not_both_party: true`
  - `permissionless_cairn_relay_outside_key_live: true`
  - `outside_verifier_assigned_live: false`
  - `outside_auditor_live: false`
  - `outside_anchorer_live: false`
  - `outside_vault_crank_live: false`
- Unit tests: **9 passed** (5 new `test_d06_no_operator_side` + 4 `test_holo_cairn`)
- Live `/v1/models` at evidence time: **159 total, 63 self_run=true, 96 self_run=false, 159 canonical=false**; 96 non-self all owned_by nvidia, model_sha null, no independent receipt-verified node fields. (`self_run=true` count is dynamic; one intermediate probe saw 123 = 27 + 96; the 96 non-self listings held.)
- Live cairn state at evidence time: before post_count 516 / task_count 195 / 66 distinct authors; after 520 / 197 / 68 (other workers also posting concurrently); verifier_pool size 2, canonical false.
- Final probe task: `fc9e9d886f84068b180e9185e09ff2a9b7e9e718670deae0bb2087334c2d4eab`;
  worker key `00fe16c0…`, outside verifier key `713bc87c…`, assigned verifier
  was configured key `161e6572…`, outside verify hash `20d8e50a…` ignored.
- Note: development runs before the final evidence run also posted clearly
  labelled D06 probe cairns (4 runs x 3 accepted = 12 probe cairns); they remain
  in the live cairn store.

## Exact evidence paths

- `results/d06_no_operator_side.json` (live probe result)
- `docs/D06_NO_OPERATOR_SIDE.md` (role matrix, raw findings, limits)
- `scripts/d06_no_operator_side.py` (reproducible live probe)
- `tests/test_d06_no_operator_side.py` (unit tests)
- `swarm/holo_cairn.py`, `docs/HOLOIO1_PUBKEY.json`, `docs/HOLOIO_MANIFEST_PIN.json`, `docs/HOLOIO_MANIFEST.json` (fetched inputs)

## Remaining gap

1. **Outside verifier/auditor**: live `verifier_pool` is a 2-key
   operator-configured allowlist (both in `staked_keys`); outside verify cairns
   are accepted by relay but ignored (`verify_unassigned_ignored`). No outside
   key is f-assigned; live audits remain first-party. Live stake tier reports
   WIRE SPL bond check enabled, but no funded outside WIRE key was available to
   exercise it and it is not reflected in the verifier_pool endpoint.
2. **Outside anchorer**: Solana memo anchoring is permissionless by chain
   design and existing pin txs were verified via two independent RPCs, but no
   funded outside Solana wallet was available to post an independent anchor tx.
3. **Outside vault crank**: no public vault crank endpoint was found in live
   OpenAPI/worker scripts; only local coin simulation exists.
4. **Independent serving nodes**: 96 non-self `/v1/models` entries are
   registry/hfindex listings (NVIDIA/Nemotron providers), not receipt-verified
   independent serving nodes.
5. **Outside gateway instance**: public ingress is unauthenticated and relay
   accepts any signed cairn, but no second outside-operated gateway instance was
   observed.

## Live vs local/sim distinction

- **Live (real public endpoints):** fresh-key claim/result/verify cairn posts and
  tampered rejection; live state/verifiers/policy/anchor/models/pubkey probes;
  two independent external Solana RPC witnesses agreeing on key-pin memo,
  manifest-pin memo, and live `/v1/models` receipt slot finality/blockTime;
  chain-pinned hr1 signature/body verification.
- **Local (tests/support only, not claimed live):** 5 mocked-helper unit tests in
  `tests/test_d06_no_operator_side.py`; 4 cached-compat `test_holo_cairn.py`
  tests. These validate parsing/agreement logic and do not fake live results.
- **Not executed live:** outside anchorer transaction, outside vault crank,
  outside f-assigned verifier/auditor, outside-operated gateway instance.
