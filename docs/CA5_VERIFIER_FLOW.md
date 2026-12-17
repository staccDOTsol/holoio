# CA5 verifier flow (live)

Live holo-gw cairn API implements: task claim lease -> result -> f-assigned verifier verify -> trust/training movement; retract slash.

- Configured verifier pool: `/etc/holowire/verifiers.json` on lt-1/chi-1 (two verifier public keys; stake_status pending coin launch).
- Signed endpoints:
  - `GET https://rpc.holosol.xyz/holoio/v1/cairns/verifiers` - verifier pool + assignment rule.
  - `GET https://rpc.holosol.xyz/holoio/v1/cairns/state` - per-task `assigned_verifier`, `assignment` (`f_assign=sha256('holoio/f-assign/1|slot|task|result_hash') mod len(eligible_pool)`), `verify_hashes_assigned`, `verify_hashes_ignored`, `trust_moved`, `training_eligible`, `retracted`, `slashed`, `trust_events`, `slash_events`; global `trust` ledger (`verifiers`, `workers`, `training_results`, `events`, `slashes`).
- Worker/claim authors are excluded from eligible verifier pool. Only the f-assigned verifier's verify moves trust and adds result to training_results. A non-assigned verify is ignored. A retract cairn on the result sets status `retracted_slashed`, records slash event, reverses trust increments and removes result from training_results.

Conformance `scripts/conformance_ca5_verifier_flow.py` -> `results/ca5_verifier_flow_conformance.json` 9/9 true:
- verifier pool endpoint signed with configured pool and rule
- state initial signed
- claim lease accepted, no trust movement
- result submit deterministically assigns verifier not worker (recomputed seed matches)
- non-assigned verifier verify ignored, no trust movement
- assigned verifier verify -> status verified_unconfirmed, trust_moved, training_eligible true
- trust ledger verifier/worker increments and training_results contains result
- retract -> retracted_slashed, slash event, training eligibility false
- retract slash restores baseline trust counts, removes result from training queue; state receipt valid
