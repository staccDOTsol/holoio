# RESULT - gap_b07 (SPEC item B07, section 11)

- **Item:** B07 - Every gate pass checked by an outside verifier (not Stacc keys)
- **Proposed status:** **blocked** (honest; maximally advanced with reproducible onboarding/invite kit)
- **Priority:** high
- **Date:** 2026-12-17

## Why blocked (exact remaining gap)

B07 requires an actual independent non-operator human/third-party key checking a
gate or live receipt. No such outside party exists yet. This worker built the
complete, reproducible outside-verifier onboarding hand-off and proved it works
on the live HoloIO-1 endpoint, but the local worker/operator run does **not**
count as outside and does **not** flip B07.

Evidence that no outside verifier exists today:
- Live `/holoio/v1/cairns/verifiers`: 2 configured keys (`161e6572...`,
  `c11e8146...`), both first-party/operator (CA5 test keys), `canonical=false`.
- Live `/holoio/v1/cairns/state`: 495 posts, 189 tasks, 54 distinct author keys,
  17 `verify` author keys, trusted verifier ledger contains only the 2
  configured pool keys; `trusted_verifier_keys_outside_pool=[]`.
- Accepted outside attestations directory: 0.

Exact blocker to close: a real non-operator human generates their own Ed25519
key on their own machine, runs `verify-receipt` against the live HoloIO-1
`hr1` receipt, signs and returns an attestation, and confirms their
non-operator identity out-of-band so the operator can run `intake
--confirm-outside-human`. Until then B07 stays blocked.

## What was added (files)

| Path | Purpose |
| --- | --- |
| `scripts/outside_verifier_onboarding.py` | Self-contained kit: `keygen`, `verify-receipt`, `attest`, `intake`, `invite`, `preflight`. Verifies live `hr1` receipts, resolves pinned key from Solana pin memo, optional exact local replay, signs/validates `holoio/outside-verifier-attestation/1` and `holo/cairn/1`, rejects first-party/simulation attestations. |
| `docs/OUTSIDE_VERIFIER_ONBOARDING.md` | Human invite + exact commands + acceptance criteria + live snapshot + what does not count. |
| `docs/OUTSIDE_VERIFIER_INVITE.json` | Machine-readable invite bundle, pinned key/model sha, endpoints, steps, script sha256. |
| `docs/FIRST_PARTY_KEYS.json` | Static operator/first-party key reject-list (pinned HoloIO-1 key + live configured pool keys). |
| `tests/test_outside_verifier_onboarding.py` | 27 offline unit tests (unittest). |
| `results/outside_verifier_onboarding.json` | Live read-only preflight evidence. |
| `results/outside_verifier_kit_local_selftest.json` | Local CLI dry run, explicitly simulation-only and not counting. |
| `RESULT.md` | This report. |

## Commands run

```bash
cd /root/holoio-swarm/workers/gap_b07
PY=/root/holoio/.venv/bin/python

# 27 offline tests
$PY -m unittest tests.test_outside_verifier_onboarding

# Generate invite bundle
$PY scripts/outside_verifier_onboarding.py invite --out docs/OUTSIDE_VERIFIER_INVITE.json

# Live preflight (read-only; fetches live HoloIO-1 receipt + cairn state)
$PY scripts/outside_verifier_onboarding.py preflight

# Local full CLI dry run (simulation only, not closure)
$PY scripts/outside_verifier_onboarding.py keygen --out /tmp/ov_dryrun/verifier_key.json --owner "LOCAL SIMULATION (operator machine)"
$PY scripts/outside_verifier_onboarding.py verify-receipt --out /tmp/ov_dryrun/receipt_check.json
$PY scripts/outside_verifier_onboarding.py attest --key /tmp/ov_dryrun/verifier_key.json --report /tmp/ov_dryrun/receipt_check.json --name "LOCAL SIMULATION" --simulation --with-cairn --out /tmp/ov_dryrun/attestation.json
$PY scripts/outside_verifier_onboarding.py intake --attestation /tmp/ov_dryrun/attestation.json --confirm-outside-human "operator self-confirm attempt" --out /tmp/ov_dryrun/intake.json
# -> exit code 2, outside_human_verifier=false (simulation rejected)
```

## Counts / results

- **Unit tests:** 27/27 pass (`scripts/outside_verifier_onboarding.py` kit:
  keygen, cairn sign/verify, hr1 signature/tamper/non-canonical checks, pin
  memo parse, attestation signature/tamper/simulation/first-party/claim
  rejection, invite, accepted-attestation directory logic).
- **Live preflight kit checks:** 9/9 true (`all_kit_checks_true=true`).
- **Live HoloIO-1 receipt check** (`GET /holoio/v1/run?task=ack&src=000000070040`):
  fetched 200; Ed25519 `hr1` signature valid against pinned key
  `f73172f0...`; canonical payload; body/input/output commitments ok;
  `verification_valid=true`.
- **Exact local replay:** true (replayed on `model.safetensors` sha256
  `4cad7640...` matching receipt model_sha; elapsed ~1.97s).
- **Solana pin memo:** read via 1 public RPC witness
  (`solana-rpc.publicnode.com`, slot 482429019), matches embedded pin + model
  sha. Second RPC (`api.mainnet-beta.solana.com`) timed out, so
  `two_witnesses_agree=false` was recorded honestly (not counted as pass).
- **Chain time:** block_time and finalized slot window verified by two
  witnesses (slot_delta 19/21, ts_delta 5169ms).
- **Live signed cairn endpoints:** `/holoio/v1/cairns/verifiers` and
  `/holoio/v1/cairns/state` `X-Holo-Receipt` Ed25519 signatures + body
  commitments verified with pinned key.
- **Live state summary:** 495 posts, 189 tasks, 54 distinct authors, 2
  configured verifier-pool keys (both first-party), 0 trusted verifiers outside
  pool, 0 accepted outside attestations.
- **Preflight output flags:** `status="blocked"`,
  `spec_b07_closed=false`, `outside_human_verifier_observed=false`,
  `honest_boundary.canonical=false`,
  `honest_boundary.local_second_key_simulation_counts=false`.
- **Local dry run:** `intake` exit 2 with
  `intake_simulation_only=true`, `intake_outside_human_verifier=false`,
  `intake_spec_b07_closed=false` even when `--confirm-outside-human` was passed.

## Evidence paths

- `results/outside_verifier_onboarding.json` (live preflight; generated
  2026-12-17T21:44:30+00:00; script sha256 matches `docs/OUTSIDE_VERIFIER_INVITE.json`)
- `results/outside_verifier_kit_local_selftest.json` (local simulation dry run)
- `docs/OUTSIDE_VERIFIER_ONBOARDING.md`
- `docs/OUTSIDE_VERIFIER_INVITE.json`
- `docs/FIRST_PARTY_KEYS.json`
- `tests/test_outside_verifier_onboarding.py`
- `scripts/outside_verifier_onboarding.py`

## Live vs local/simulation distinction

- **Live (real public endpoints used):** live HoloIO-1 receipt fetch/signature/
  commitment verification/exact replay; live Solana pin memo read via public
  RPC; live signed `/holoio/v1/cairns/verifiers` and `/holoio/v1/cairns/state`
  reads. Preflight was performed by the operator/worker and is explicitly
  `this_run_was_operator_first_party=true`, `outside_human_party_yet=false`.
- **Local/simulation only:** all 27 unit tests; the local CLI dry run
  (fresh local key + `--simulation`), which is flagged simulation-only and
  rejected by intake. Neither counts for B07.
- **Not claimed:** no live deployment, no outside verification, no gate pass
  checked by an outside party. `spec_reindex.json` B07 remains `blocked`.
