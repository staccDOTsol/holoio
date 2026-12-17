# RESULT — gap_u19 / U19

**Item:** `U19` (section 21, priority med)
**Title:** Context-window discipline: default llama.cpp -c 1024, deterministic head+tail compaction, bounded prior, output token reserve, compacted retry + drop-turn self-heal (`HOLOIO_USERLAND_CONTEXT_COMPACT` / `HOLOIO_USERLAND_SELFHEAL`)
**Proposed status:** `pass`

## Justification

The previous gap was missing reproducible runtime evidence proving compaction/self-heal actually
fired. I exercised the exact `holoio-userland` v0.2.0 release artifacts (agent, llama-completion
binary, GGUF model, rootfs container) independently in this worker:

- Real over-budget prompt (19.5k-char boot task) triggered `HOLOIO_USERLAND_CONTEXT_COMPACT`
  both on host and inside the shipped release rootfs (`podman --network none`), with `orig_chars`
  → `sent_chars` reduction, `-c 1024 -n 180` on the actual llama argv, real llama stderr
  `n_ctx = 1024`, head+tail preservation, dropped middle filler, and verified `hr1` receipts.
- Deterministic compaction and output-token reserve invariants (`prompt_tokens_est + max_new <= 1024`)
  passed across lengths 0..100k and `max_new` 8/64/180; retry factor budgets 1.0/0.5/0.2 are
  progressive and reserve-safe.
- Compacted retry fired `HOLOIO_USERLAND_SELFHEAL` (`retry_compact` failures then
  `compacted_retry` recovered) at attempt 2 and attempt 3 on host, and attempt 2 inside the
  release container; every successful call used the real release binary and model.
- Drop-turn self-heal fired in the autonomous loop after three failed retries; process stayed
  alive and the next turn produced a valid receipt (turn sequence `[1, 3]`).
- Bounded rotating prior stayed at ≤4 entries (≤300 chars each) over 6 turns and prior text was
  never sent into later prompts; journal rotated at >2 MB.

## Files added / changed

- Added `scripts/u19_context_stress.py` — reproducible harness (unit + host E2E + release container E2E).
- Added `bin/llama-completion` — transparent wrapper (logs argv/prompt metadata; optional deterministic
  failure injection; otherwise runs exact release `llama-completion`).
- Added `results/u19_context_stress.json` — structured evidence (`all_true: true`).
- Added `results/u19_context_stress_run.log` — full harness run output.
- Added `results/u19_work/` — per-test stdout, llama argv/stderr, state receipts, prior snapshots.
- Added `results/u19_container_stage/llama-completion` — staged wrapper for container retry test.
- Added `docs/U19_CONTEXT_DISCIPLINE_EVIDENCE.md` — evidence writeup.
- Added `userland_src/` — fetched release/main source references (`SPEC.md`, `README.md`,
  `agent/userland_agent.py`, `verify_receipt.py`, `results/v0.2.0/*.json`, boot task, init).
- Added downloaded pinned release artifacts (large): `release/v0.2.0/rootfs.tar.gz`,
  `release/v0.2.0/SHA256SUMS`, extracted release agent/llama/libs,
  `models/HoloIO-Qwen3.5-0.8B-abliterated-v3-Q4_K_M.gguf`.
- Podman image `localhost/holoio-userland-u19:v0.2.0` imported from the release `rootfs.tar.gz`
  (stored in podman container storage outside cwd).
- No modifications were made to the release `userland_agent.py`; it was exercised as shipped.

## Commands run

```bash
cd /root/holoio-swarm/workers/gap_u19

# Download/reference release artifacts, verify hashes
sha256sum release/v0.2.0/rootfs.tar.gz
# 48da637dbd6e38a2492f431995cec7d1d02a11b519052b995999845816ab179d
sha256sum models/HoloIO-Qwen3.5-0.8B-abliterated-v3-Q4_K_M.gguf
# 98329d119591b3932b8f7095e28be423690fd2c5e3c7a225d6a208747fc0e99b
sha256sum release/v0.2.0/extracted/usr/local/bin/userland_agent.py
# 17b489c7a0ec1ef81a0e8584d13e6cd998bd40ec3f725e91c7f5d18b19b7aa7c

# Import exact release rootfs for container E2E
podman import release/v0.2.0/rootfs.tar.gz localhost/holoio-userland-u19:v0.2.0

# Run full U19 harness
/root/holoio/.venv/bin/python scripts/u19_context_stress.py \
  > results/u19_context_stress_run.log 2>&1
# rc=0, ~1m47s wall; all_true=true
```

## Test counts

- Test run: 1 full harness execution, exit 0 (`results/u19_context_stress.json` `all_true: true`).
- **114/114 boolean checks true** across 9 evidence groups:
  - artifacts 5/5, units 9/9, host_oneshot_overflow 18/18,
    host_compacted_retry_attempt2 17/17, host_compacted_retry_attempt3 17/17,
    host_drop_turn_selfheal 11/11, host_bounded_prior 10/10,
    container_release_overflow 12/12, container_release_retry 15/15.
- Plus 2 derived rollups true (`context_overflow_event_seen`, `selfheal_retry_and_drop_turn_event_seen`).
- 0 failures / 0 error events in verified runs.

## Exact evidence paths

- `results/u19_context_stress.json`
- `results/u19_context_stress_run.log`
- `docs/U19_CONTEXT_DISCIPLINE_EVIDENCE.md`
- `results/u19_work/host_oneshot_overflow/` (stdout.log, llama_argv.jsonl, llama_stderr.log, state/)
- `results/u19_work/host_retry_attempt2/`, `results/u19_work/host_retry_attempt3/`
- `results/u19_work/host_drop_turn/`
- `results/u19_work/host_bounded_prior/`
- `results/u19_work/container_overflow/`, `results/u19_work/container_retry/`

## Remaining gap / limitations

- **Local, not live.** No live deployment (`live_deployed=false`) and no ISO/QEMU boot in this
  worker; evidence is local host + exact release rootfs container (`podman --network none`).
- **Retry/drop-turn failure injection is simulated.** The wrapper deterministically exits 1 on a
  prompt-length threshold or call index to force retry/drop-turn paths; successful retries run the
  exact release llama-completion + GGUF. Real overflow compaction (no simulated failure) was run
  on host and in the release container.
- **Minor observability nuance (non-blocking):** if an initially under-budget prompt fails and a
  later retry factor causes compaction, the prompt has the compaction marker and `SELFHEAL` carries
  `compacted:true`, but a separate `HOLOIO_USERLAND_CONTEXT_COMPACT` event is not emitted
  (that event is only emitted when the initial normal-budget prompt compacts). Invariant 4b
  behavior itself passed.
- Main repo `spec_reindex.json` status not edited by this worker; parent aggregator should fold this
  evidence into U19 scoring.
