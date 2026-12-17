# RESULT — gap_g14 (G14: Ladder order / no skip / no concurrent rung training)

## Item
- **ID:** G14 (Goal)
- **Title:** Ladder order: next rung starts only after current published; nothing skipped; two rungs never train at once
- **Baseline status:** miss
- **Proposed status:** **partial** (maximal honest advance; not pass)
- **Justification:** The ladder guard is now implemented with a real cross-process lease (`fcntl.flock`), order/publish-condition enforcement, and a tamper-evident hash-chained ledger (14/14 tests). Live ops reconciliation actually queried RunPod GraphQL, Hugging Face, `rpc.holosol.xyz/v1/models`, public GitHub configs and the public v0.50 audit: there are **0 active rung-training pods right now**, **no HoloIO-5/6/7 HF repos**, and **only holoio-1/holoio-2 listed in `/v1/models`**. However, the historical H5/H6/H7 concurrent/unpublished facts remain recorded (public audit G14/M02/M07 + `configs/holoio6.json`/`holoio7.json` "training in progress" notes), H2–H7 do not meet all §19 publish conditions (strict §19 published = `holoio-1` only), and the guard is **local/CLI only, not wired into live RunPod/Cherry provisioning or a live guard endpoint**. Therefore G14 cannot honestly flip to pass; it advances from miss to partial.

## Files added / changed
- `scripts/ladder_guard.py` — new guard CLI/library:
  - single training lease with `fcntl.flock`; blocks concurrent starts and skips/unpublished-previous starts; only earliest-unpublished rung is eligible for start/publish; same-rung retry allowed after finish/fail
  - publish gate for all six §19 checks (fresh seed beats previous, exact replay on apple_metal + amd_vulkan different machines, served receipt model_sha, manifest slot, two Solana witnesses, HF card + GitHub)
  - atomic state writes + SHA-256 hash-chained event ledger + `verify`
  - `reconcile-live` / `reconcile-snapshot` live-ops reconciliation (RunPod/HF/rpc models/GitHub configs/public audit) and guard-state generation
- `tests/test_ladder_guard.py` — **14 tests** covering skip/unpublished/concurrent blocks, retry, cross-process 4-way race (1 lease winner / 3 blocked), publish conditions, ledger tamper detection, pod classification, and reconciliation of the real live snapshot
- `docs/LADDER_GUARD.md` — spec mapping, guard semantics, live reconciliation findings, reproduce commands, honest limitations
- `results/g14_ladder_live_snapshot.json` — sanitized live snapshot captured 2026-12-17T20:31:35Z (no credentials)
- `results/g14_ladder_live_reconciliation.json` — reconciled live state
- `results/g14_ladder_guard_state.json` — guard state seeded from live reconciliation (`active=null`, ledger verified)
- `results/g14_ladder_guard_status.json`, `results/g14_ladder_guard_verify.json` — saved `status` / `verify` outputs
- `results/g14_ladder_guard_demo.json` — real CLI runs on temporary state copies: H3–H7 start exits 2 `previous_rung_not_published`; H2 start succeeds; H3 while H2 active exits 2 `concurrent_training_blocked`; ledger verifies
- `results/g14_ladder_guard_tests.json` — test outcome (14 run, 0 failures, 0 errors, 0 skipped)
- `results/g14_proposed_spec_update.json` — proposed G14 spec-reindex update text (status partial)

## Commands run
```bash
cd /root/holoio-swarm/workers/gap_g14
/root/holoio/.venv/bin/python -m py_compile scripts/ladder_guard.py
/root/holoio/.venv/bin/python scripts/ladder_guard.py reconcile-live \
  --snapshot-out results/g14_ladder_live_snapshot.json \
  --out results/g14_ladder_live_reconciliation.json \
  --state-out results/g14_ladder_guard_state.json
/root/holoio/.venv/bin/python tests/test_ladder_guard.py
# 14 tests OK (also verified via: /root/holoio/.venv/bin/python -m unittest tests.test_ladder_guard -v)
/root/holoio/.venv/bin/python scripts/ladder_guard.py --state results/g14_ladder_guard_state.json status \
  > results/g14_ladder_guard_status.json
/root/holoio/.venv/bin/python scripts/ladder_guard.py --state results/g14_ladder_guard_state.json verify \
  > results/g14_ladder_guard_verify.json
```
Live probes performed by `reconcile-live`:
- RunPod GraphQL `myself.pods` (using server `/etc/holoio/env` key; key not stored in outputs)
- `https://huggingface.co/api/models?author=staccs&search=HoloIO&limit=100`
- `https://rpc.holosol.xyz/v1/models`
- `https://raw.githubusercontent.com/staccDOTsol/holoio/main/configs/holoio3..7.json`
- `https://raw.githubusercontent.com/staccDOTsol/holoio/main/scripts/spec_v050_audit.py`

## Test counts
- `tests/test_ladder_guard.py`: **14 tests, 14 passed, 0 failed, 0 errors, 0 skipped** (`results/g14_ladder_guard_tests.json`)
- Cross-process race: 4 concurrent `start holoio-2` processes → exactly 1 exit 0, 3 exit 2; ledger has 1 `start` + 3 `start_blocked`, hash chain valid.
- Live snapshot fixture: published strict §19 = `["holoio-1"]`; earliest eligible = `holoio-2`; guard blocks H3–H7; live active rung-training pods = 0.

## Key live evidence (captured 2026-12-17T20:31:35Z)
- **RunPod:** 4 pods returned; RUNNING = `aichat-fyi-web-recovery` ($0.08/hr, unrelated) and `holoio-qwen4-specialists` ($1.39/hr, specialist pod allowed in parallel); EXITED = 2; **active rung-training pods = 0**.
- **HF `staccs` HoloIO search:** 9 repos including `HoloIO-1..4`, `HoloIO-1-ONNX`, specialist repos; **no HoloIO-5/6/7 repo**.
- **`/v1/models`:** 159 models; HoloIO rungs listed = `holoio-1` (`/holoio/v1/run`) and `holoio-2` (`/holoio/v2/run`) only; H3–H7 not listed.
- **GitHub configs:** `configs/holoio5/6/7.json` present; `holoio6`/`holoio7` previous-rung note = `"training in progress"`.
- **Public audit:** G14/M02/M07 record historical `H5/H6/H7 concurrent training/unfinished per session state`.
- **Reconciliation verdict:** `historical_concurrent_overlap.detected=true` (H5/H6/H7), `historical_unpublished_rungs_unresolved=true`, `live_active_rung_training=false`, `live_concurrent_rung_training_violation=false`, `can_g14_pass_now=false`.

## Remaining gap
1. Historical concurrent H5/H6/H7 training and unpublished rungs remain; they cannot be undone locally and no rung was trained/published by this worker.
2. H2–H7 still lack one or more §19 publish conditions (H2/H3/H4 missing exact replay / receipt serving / Solana pinning or fresh-seed win; H5/H6/H7 have no final checkpoints/evals/HF cards).
3. The guard is not deployed as a live service/endpoint and is not yet called by every RunPod/Cherry provisioning path (`live_guard_service_or_endpoint_deployed=false`, `live_rung_deployment_interceptor_installed=false`); an out-of-band pod could still be created without consulting it.
4. Publication-check evidence for H1–H4 combines live HF/models probes with public v0.50 audit items M03–M07; evals/exact-replay were not re-run here.

## Live vs local / simulated distinction
- **Live probes (real):** RunPod GraphQL pod list, Hugging Face repo search, `rpc.holosol.xyz/v1/models`, public GitHub configs and public audit script; results stored in `results/g14_ladder_live_snapshot.json` and `results/g14_ladder_live_reconciliation.json`.
- **Local only:** guard state machine, file-lock concurrency tests, CLI demo on temporary state copies, and reconciliation logic. No live deployment, no new rung training, no publication, no live endpoint. `live_deployed=false`; `new_live_deployment=false`.
