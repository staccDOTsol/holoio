# gap_m02 — RESULT

**Item:** M02 (section 19) — *Standing order: one rung at a time; next starts only after current published; never skip; two rungs never train at once*
**Proposed status:** **partial** (advanced from miss; not a pass)
**Date:** 2026-12-17 (chi-1 server time)
**Worker:** gap_m02

## Justification

What was closed / advanced with real evidence:

1. **Current live state reconciled (live, not simulated).** Live RunPod v2 `/pods`
   (HTTP 200), Hugging Face `author=staccs` (HTTP 200) and
   `https://rpc.holosol.xyz/v1/models` (HTTP 200, 159 models) were queried:
   - **0 rung-training pods currently running.** The only running GPU pods are
     `holoio-chat-gpu` (service, $0.89/hr) and `holoio-qwen4-specialists` (specialist
     fleet, allowed by §19), plus `aichat-fyi-web-recovery` (service). 0 local
     `train_holoio*` processes on chi-1.
   - **H5/H6/H7 are absent**, not "in flight": 0 live RunPod pods, 0 chi-1 artifacts,
     0 public HF repos (`staccs/HoloIO-1..4` only). They are recorded as `not_started`.
   - Reconciled ledger (`results/ladder_state.json`): `published=[holoio-1]`,
     `holoio-2=trained_unpublished` (394/436 seed 7007), `holoio-3=trained_unpublished`
     (v4 432/436 seed 9109 > H2 390/436), `holoio-4=failed` (final 428/436 < H3 432/436),
     `holoio-5/6/7=not_started`, `active=null`, `next_rung=holoio-2`.
2. **Guard implemented and wired in.** `scripts/ladder_guard.py` uses a file-locked
   ledger that blocks concurrent starts, skipped rungs, starting before the previous
   rung is published, and publishing without all five §19 conditions; failed rungs can
   be retried but never skipped. `scripts/ladder_reconcile.py` also classifies live
   pods and detects historical overlap. Guard hooks added to
   `scripts/train_holoio_ladder.py`, `scripts/train_holoio3.py`,
   `scripts/train_holoio3_redesign.py` and `scripts/cherry_provision_ladder.py`.
   Tests: **23/23 pass** (`tests/test_ladder_guard.py`).
3. **Guard probe results** against a temp copy of the reconciled ledger:
   skip to H5 blocked, H3 before H2 published blocked, concurrent second start blocked,
   publish without full evidence blocked; publish with full evidence and starting H3
   after H2 publish allowed.
4. **Historical violations recorded honestly, not erased.** Real reaper/watch logs show
   HoloIO-3 and HoloIO-4 training overlapped **05:15–05:47Z** on 2026-12-17
   (H3 04:43:30–05:47:38Z, H4 05:15:13–07:25:50Z) and both trained while earlier rungs
   were unpublished. Three violations are stored in `results/ladder_state.json`:
   H3 out-of-order, H4 out-of-order, H3/H4 concurrent training overlap.

Why not `pass` (remaining gap):

- Historical out-of-order/concurrent training of HoloIO-3/HoloIO-4 cannot be undone.
- The published chain still stops at HoloIO-1. HoloIO-2's publish conditions (exact
  replay on two hardware families, receipt serving, Solana memo pin) are still unmet,
  so the guard correctly blocks starting any further rung (including H5/H6/H7).
- Guard is process/ledger enforcement on chi-1 + shipped training/provisioner scripts;
  it is not a kernel-level control against an operator bypassing the guard scripts.

## Files added / changed

Added:
- `scripts/ladder_guard.py` — locked ladder ledger, concurrency/order/publish guards,
  pod classifier, historical overlap detector, live conflict check, preflight,
  observed-state reconciliation with violation preservation.
- `scripts/ladder_reconcile.py` — live RunPod/HF/rpc/models/artifact/process
  reconciliation and guard probes.
- `tests/test_ladder_guard.py` — 23 tests (concurrency race, skip, unpublished block,
  publish conditions, retry, stale/live pod conflict, pod classification, historical
  overlap, reconciliation invariants, offline CLI, trainer/provisioner guard blocks).
- `docs/LADDER_GUARD.md` — rules, commands, live result, honest limits.
- `results/m02/artifacts/*` — snapshots of real chi-1 artifacts with SHA-256 in report
  (`eval_holoio2_seed7007.json`, `eval_holoio3_v4_seed9109.json`,
  `eval_holoio4_seed9109.json`, `holoio3_v4_seed9109_vs_holoio2.json`,
  `holoio4_reaper.json`, and H3/H4 reaper/watch logs).
- `results/ladder_state.json` — reconciled guard ledger.
- `results/ladder_live_reconciliation.json` — full live + local reconciliation report.
- `results/m02/ladder_guard_tests.txt`, `results/m02/reconcile_live_stdout.json`.

Modified:
- `scripts/train_holoio_ladder.py`, `scripts/train_holoio3.py`,
  `scripts/train_holoio3_redesign.py` — acquire guard before training, finish/abort on
  exit; `--guard-state` / `HOLOIO_LADDER_STATE`.
- `scripts/cherry_provision_ladder.py` — `preflight()` guard gate before provisioning
  (`status=blocked_ladder_guard`), `--config` and `--guard-state`.
- `scripts/spec_v050_audit.py` — M02 and G14 statuses/evidence updated from `miss` to
  `partial` using the live reconciliation; `results/spec_v050_audit.json` and
  `docs/SPEC_v050_STATUS.md` regenerated (210 pass / 25 partial / 23 miss; was
  210/23/25).
- `spec_reindex.py` — G14 update text refreshed (not regenerated; see limitations).

## Commands run (all final state)

```bash
cd /root/holoio-swarm/workers/gap_m02
/root/holoio/.venv/bin/python scripts/ladder_reconcile.py
# RC=0; 3 live HTTP 200 probes; checks: 0 training pods, 0 local train procs,
# H5/H6/H7 repos/artifacts/pods all 0, 3 historical violations, all guard blocks true

/root/holoio/.venv/bin/python -m unittest tests.test_ladder_guard -v
# RC=0; Ran 23 tests — OK (saved results/m02/ladder_guard_tests.txt)

/root/holoio/.venv/bin/python scripts/spec_v050_audit.py
# RC=0; results/spec_v050_audit.json: M02 partial, G14 partial;
# counts pass=210 partial=25 miss=23 (was 210/23/25)

# guard-block smoke checks for the other trainers (temp guard state, no training started):
/root/holoio/.venv/bin/python scripts/train_holoio3_redesign.py --guard-state <tmp>/state.json
# RC=1 guard_blocked RungOrderError (holoio-2 not published)
/root/holoio/.venv/bin/python scripts/train_holoio3.py --config <tmp>/holoio3.json --guard-state <tmp>/state.json
# RC=1 guard_blocked RungOrderError (holoio-2 not published)
```

## Test counts

- `tests.test_ladder_guard`: **23 tests, 23 passed, 0 failed, 0 skipped** (0.18–0.30s).
  Includes live-pod classification fixture tests, thread race, reconciliation offline CLI,
  trainer subprocess guard block, provisioner subprocess guard block.
- Live probes in reconciliation: RunPod `/v2/pods` 200, HF `author=staccs` 200,
  rpc `/v1/models` 200 (159 models; holoio-1 + holoio-2 listed, canonical=false).
- Audit result counts after regeneration: 210 pass / 25 partial / 23 miss (258 total).

## Exact evidence paths

- `results/ladder_live_reconciliation.json` — live snapshots, artifact hashes,
  historical training intervals/overlap, guard probes, checks, honest limits.
- `results/ladder_state.json` — reconciled ledger + 3 historical violations + events.
- `results/spec_v050_audit.json` — M02/G14 partial entries with evidence/gap.
- `docs/LADDER_GUARD.md` — narrative and commands.
- `docs/SPEC_v050_STATUS.md` — regenerated audit table.
- `results/m02/artifacts/` — real artifact/log snapshots used for hashes/evals.
- `results/m02/ladder_guard_tests.txt` — test transcript.
- `results/m02/reconcile_live_stdout.json` — reconciliation stdout summary.

## Live vs local/sim distinction

- **Live observed:** RunPod pod inventory (via authenticated v2 API; key read from
  `/etc/holoio/env`, never written to outputs), public HF `staccs` model listing,
  public `rpc.holosol.xyz/v1/models`. This is observation/reconciliation, not a new
  deployment; `live_deployed` for the guard service itself = **false** (no production
  service was deployed or restarted by this worker).
- **Local code/tests:** guard module, reconciliation script, trainer/provisioner hooks,
  23 tests, offline reconciliation test against bundled real artifacts.
- **Simulated/fixture only:** pod-classification conflict fixtures and guard probes
  use synthetic/temp ledgers; historical overlap is computed from real reaper/watch log
  timestamps already on chi-1.

## Honest limitations

- Historical H3/H4 concurrent/out-of-order training is real and cannot be unwound;
  M02 remains `partial` for that reason even though the guard now prevents recurrence.
- H5/H6/H7 never appear in current live pods, local artifacts, or public HF; the prior
  audit claim "H5/H6/H7 training concurrently" could not be corroborated and no
  recoverable checkpoints/pod IDs exist. They remain unfinished/unstarted (M07).
- `spec_reindex.py` in this worker layout resolves `ROOT=parents[1]` outside the worker
  cwd, so it was not re-run here; `results/spec_v050_audit.json` and M02/G14 evidence
  were regenerated directly. The top-level `spec_reindex.json` baseline was not edited.
- Guard covers chi-1 local processes and RunPod API pods only; lt-1 local processes and
  an operator deliberately bypassing the scripts are not prevented.
