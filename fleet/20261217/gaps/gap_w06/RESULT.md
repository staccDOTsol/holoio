# RESULT — W06 (Wave2 verifier audit pipeline)

## Item
- **ID:** W06 | **Section:** 23 | **Priority:** high
- **Title:** Wave2 verifier audit pipeline: two distinct non-worker verifier keys, VRF beacon/ticket spot checks, replay verify, retract/k=2 slash/bounty, availability attestations, canonical expert gate, honest outside_human_verifier flag
- **Proposed status:** `partial` (maximally advanced over the previous local-only artifact)

### Justification
All W06 pipeline checks now pass with real reproducible evidence and are materially stronger than the prior W47 artifact:

- `scripts/verifier_audit_pipeline.py` implements the full pipeline and `tests/test_verifier_audit_pipeline.py` has **21/21 tests passing**.
- Live evidence run: **19/19 checks true**, `all_local_checks_pass=true`, 20 live HoloIO-1 receipts verified (Ed25519, canonical payload, model/input/output/body commitments), a live Solana finalized-slot blockhash beacon at receipt batch slot + D=32 read from **two agreeing RPC witnesses**, committee threshold VRF (t=3/n=5) + stalled fallback doubling p_audit, VRF ticket selection/assignment, **1 live receipt spot-check replayed successfully with the local reference kernel**, local negative tampered-receipt replay failure + slash, 4 slash events with 50/50 bounty/burn, 16 canonical-expert manifest cases, and m=2 availability attestations.
- Status remains `partial` because the two verifier keys are **locally generated deterministic Ed25519 keys, not independent outside humans/operators**; the committee VRF reveal keys are local simulation keys (only the Solana slot hash is live); stake/slash/bounty/challenge accounting is a **local ledger simulation** (no live Solana stake/bond/slash transactions); and therefore `canonical=false`, `live_deployed=false`, `live_stake_or_slash=false`, `outside_human_verifier=false` with reason `no_independent_key_or_source_configured`.
- This does **not** flip live PT3/CN3/CN6/D06/F03 partial items or B07 blocked; their live gaps remain unchanged. The pipeline now exposes `--outside-verifier-keys` / `HOLOIO_OUTSIDE_VERIFIER_KEYS` so a genuinely independent external key source can be wired in later without changing code.

## Files added / changed
No existing repo files were modified. Added:
- `scripts/verifier_audit_pipeline.py` — self-contained W06 verifier audit pipeline (CLI + importable API).
- `tests/test_verifier_audit_pipeline.py` — 21 unit/behavior tests (unittest).
- `results/verifier_audit_pipeline.json` — primary live+local evidence.
- `inputs/wave2/w06/verifier_audit_pipeline.json` — identical evidence copy.
- `inputs/wave2/w47/verifier_audit_pipeline.json` — identical evidence copy at prior evidence path.
- `RESULT.md` — this file.

SHA256:
- `results/verifier_audit_pipeline.json` = `5fdf3f4c1701fdecb300d7dd1fe365ed6a57e2433dc5ec881dd9407fd6739c4a`
- `scripts/verifier_audit_pipeline.py` = `21655da134bf1edbb0eebbf0046ae41de986063b671d24c79b3a3cf6ff7e5345`
- `tests/test_verifier_audit_pipeline.py` = `3f052e1f66a197eae8646e7cad01ab7236f7cad5ba70b2f4b9954e414e2268e3`

## Commands run
1. Live pipeline evidence run:
   ```
   /root/holoio/.venv/bin/python scripts/verifier_audit_pipeline.py --receipts 20 --out results/verifier_audit_pipeline.json
   ```
   Result: exit 0, `all_local_checks_pass=true`, `checks_passed=19/19`, elapsed 46.4s.
2. Tests:
   ```
   /root/holoio/.venv/bin/python -m unittest discover -s tests -p "test_verifier_audit_pipeline.py" -v
   ```
   Result: `Ran 21 tests ... OK` (0.237s).
3. Compile check:
   ```
   /root/holoio/.venv/bin/python -m py_compile scripts/verifier_audit_pipeline.py
   ```
   Result: OK.
4. Offline/local smoke run (also exercised by test):
   ```
   /root/holoio/.venv/bin/python scripts/verifier_audit_pipeline.py --offline --out /tmp/w06_offline.json
   ```
   Result: local pipeline 18/19 checks pass (only live pubkey fetch is intentionally false offline), 16 manifest cases, 4 slash events, 2 local spotchecks.

## Evidence summary
- **Checks:** 19/19 true; `audit_partials_local_checks` = `PT3=true, CN3=true, CN6=true, D06=true, F03=true, B07=true`.
- **Metrics:** receipts=26 (20 live + 6 local), live structurally valid=20/20, spotchecks=3 (1 live selected+replayed pass, 1 local honest pass, 1 local tampered fail), replayed receipts=3, slash_events=4, bond_burns=1, manifest_cases=16, availability_attestations=2, verifier_keys=2.
- **Two distinct non-worker verifier keys:** public keys distinct from worker/expert-owner/node (local deterministic Ed25519), staked, different owners/funding, conflict-graph distance >=2; deterministic stake-weighted assignment excludes worker/owner/colluders.
- **Live replay evidence:** live `/holoio/v1/pubkey` `public_key_hex=f73172...` and `model_sha=4cad764072a70523573cc0e312b7be039fb86ebbe98624ae59b049de2b5f5b9f` matched local `model.safetensors` SHA256; 20 live `/holoio/v1/run?task=frame&src=...` receipts signature+commitments valid; one live selected receipt (`06bc7ff1...`, slot 482742763) replayed exactly with local `NumpyByteLlama` reference kernel.
- **Live beacon evidence:** Solana finalized slot `482742831` blockhash `3KjkrvbMjUijaz2CmNTgoSTCu1hLGUXwHZh6PS965zUu` read from `api.mainnet-beta.solana.com` and `solana-rpc.publicnode.com` with `witness_count=2`, `witnesses_agree=true`; beacon at receipt batch slot + D=32, then threshold committee VRF (3/5) combined with slot hash.
- **Retract / k=2 slash / bounty:** k=1 not upheld, k=2 upheld, late retract after W rejected; open challenge bond returned + 50% bounty; 50% burn conserved; bad verifier covering a mismatch slashed on k=2 retract; random-audit bad verifier slash; frivolous challenge bond burned with accused untouched; honest node zero slashes through disputes.
- **Availability attestations:** m=2 distinct nodes with signed section-7 logit-hash challenge accepted; m=1, duplicate node, wrong expert, forged logit, future slot, bad signature all rejected.
- **Canonical expert gate:** 16 cases cover worker self-verify, one verifier, unstaked verifier, owner/funding colluder, k=2 canonical, median below bar, eval-set mismatch, W not elapsed, upheld retract k=2, single-supporter retract, insufficient m, duplicate availability, wrong logit, general-set regression, tolerance-band noise accepted, late retract after W ignored. `f_manifest` deterministic across shuffled input order; signed manifest verifies.

## Live vs local / simulation distinction
- **Live network used (`live_network_used=true`):** HoloIO-1 `/holoio/v1/run` receipt collection, `/holoio/v1/pubkey` pin check against local `model.safetensors`, and Solana finalized slot blockhash from two RPC witnesses.
- **Local / simulation only:**
  - two verifier keys (plus helper verifier/committee/availability/challenger keys) are locally generated deterministic Ed25519 keys; not independent outside humans/operators;
  - threshold committee VRF reveal keys are local simulation keys (slot hash/seed source is live Solana);
  - local receipts and forced local spotcheck cases are synthetic and clearly labeled `source="local"`; tampered output fails local reference-kernel replay and triggers a local slash accounting event;
  - stake sizing, slash/bounty/burn, challenge bond, and ledger balances are local accounting simulation only (`live_stake_or_slash=false`); no live Solana bond/slash transaction was submitted;
  - availability attestations and canonical manifest gate cases are local deterministic protocol simulation;
  - honest flags: `canonical=false`, `live_deployed=false`, `outside_human_verifier=false`, reason `no_independent_key_or_source_configured`.

## Remaining gap
- Independent outside human/third-party verifier keys and actual outside-party replay/verify/retract signatures on live receipts are still absent (`B07` remains blocked; `outside_human_verifier=false`).
- No live staked bond, VRF-assigned live audit committee, or on-chain slash/bounty/burn transaction exists yet; live PT3/CN3/CN6/D06/F03 remain partial and canonical remains false.
- The pipeline now supports external verifier key configuration (`--outside-verifier-keys` / `HOLOIO_OUTSIDE_VERIFIER_KEYS` requiring `independent_outside_party=true` + >=2 distinct pubkeys + non-local source), but no such key source is configured in this run.
