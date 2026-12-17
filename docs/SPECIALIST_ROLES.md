# Personal lane and specialist roles

Implemented in `swarm/specialist_roles.py`, tested by `tests/test_specialist_roles.py` (4 tests passing, including real Lean 4 kernel checks with local toolchain v4.36.0).

- Personal lane (`L04`, `PL1`): `PersonalLane` registers per-user private adapters under `user:<pubkey>` with signed `holoio/personal-manifest/1`, owner-only access, public manifest filtering, and SpillKV memory policy (GPU cache only bounds; host storage and re-read time not bounded).
- Transport specialist (`CA6`): ranks transports by latency/cost/reach/censorship/anchor metrics, picks anchorers by anchor rate and time-to-anchor, marks itself non-canonical; any agent can run its own.
- Leanify specialist (`CA7`): runs Lean 4 kernel on proof source, emits signed verify cairn with kernel hash/version and proof hash; valid and invalid proof tests pass.
- Nash specialist (`CA8`): evaluates mechanism changes for profitable deviations, blocks changes with a profitable deviation, emits signed Nash cairn with consistency verification.

Honest limits: these are local role/runtime implementations with tests; they are not yet deployed as paid live specialist rows or connected to the staked verifier network.
