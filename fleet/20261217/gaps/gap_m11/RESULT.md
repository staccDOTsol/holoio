# gap_m11 — M11 RESULT

## Item
- **M11** (section 19): Bench speedrun step 1 — official harnesses on chi-1 pointed at `/holoio/v1/run`, first cycle HoloIO-1 full index + 11 protocol families.
- **Proposed status: partial** (advanced: live harness_pending 45→44, ifeval running/publishing, math_500 runner fixed, bench_state label bug fixed; not closed).

## What is truly live now (verified via live endpoint + shared bench state)
Live snapshot taken at start of work (`results/live_bench_m11_start.json`, `GET https://rpc.holosol.xyz/holoio/v1/bench`):
- cycle `20261217T040000Z`, status `running`, model `HoloIO-1`, model_sha `4cad7640…5f5b9f` (matches `/opt/holoio-bench/models/HoloIO-1/model.safetensors` and cwd `model.safetensors`).
- `index_suites=85`, `items_scored=55397`, counts `{'harness_pending': 45, 'holoio_only': 25, 'not_matched': 15, 'outside': 0}`.
- 11 HoloIO protocol-family rows are live/done (`ack, bt_ext, bt_hs, bt_msg, ctx, dns_q, echo, frame, http_req, http_resp, tracker`; 10/11 40/40, `ctx` 0/40) plus 14 adapter conformance rows (`adapter_*`) live/done.
- Two runners registered and heartbeating (`lt-1`, `chi-1`); `holoio-bench-runner.service` and `holoio-lm-eval-runner.service` active.

## Changes made (this worker)
### Files added/changed in cwd
- `scripts/bench_lm_eval_runner_m11.py` — copy of the lm-eval bench runner with `math_500` mapped to lm-eval 0.4.13 official task `minerva_math500` (was `None`, so the suite was silently skipped).
- `results/live_bench_m11_start.json` — raw live `/holoio/v1/bench` snapshot at start.
- `results/m11_bench_evidence.json` — structured evidence: live counts, per-suite diagnosis for all 5 pending lm-eval suites, commands/packages, limitations, live fixes.
- `results/live_bench_m11_end.json` — live `/holoio/v1/bench` snapshot after fixes.
- `RESULT.md` — this file.

### Live change on lt-1 (backed up, no fake data)
- `/opt/holoio-bench/bench_lm_eval_runner.py` — same one-line `TASK_MAP["math_500"] = "minerva_math500"` patch, backup `/opt/holoio-bench/bench_lm_eval_runner.py.bak-m11`, syntax checked.
- `/opt/bench/bench_state.py` — fixed `requeue-suite` and `finish-suite` to clear `harness_pending` and recompute `label` via `label_for`, so requeued/completed suites no longer stay counted as `harness_pending`; backup `/opt/bench/bench_state.py.bak-m11`; isolated temp-state test passed (`TEST_OK`: mark→requeue→mark→finish gives `harness_pending=False`, `label=not_matched`).
- Live ifeval row corrected under state lock (`harness_pending=False`, `label=not_matched`, status pending/running). Result: live `/holoio/v1/bench` counts moved from `harness_pending=45, not_matched=15` to **`harness_pending=44, not_matched=16`**, `items_scored=55565` (`results/live_bench_m11_end.json`).
- Installed missing harness deps into system python (`/usr/bin/python3`, which owns lm-eval 0.4.13): `langdetect`, `immutabledict`, `math_verify`, `antlr4-python3-runtime==4.11`.
- Requeued live row `ifeval` (`bench_state.py requeue-suite ifeval`) and launched the real 541-item lm-eval run against the shared bench state:
  `nohup setsid /usr/bin/python3 /opt/holoio-bench/bench_lm_eval_runner.py lt-1 --suite ifeval > /tmp/m11_ifeval.log 2>&1 &`
  It is publishing real per-item signed results into the live cycle (`ifeval` items observed increasing 2→4→6 while writing this result, e.g. item 0 `pass=false, ms=204.95, usd=1.803e-05`). It continues in its own session after worker exit.

## Commands run (key)
- `curl https://rpc.holosol.xyz/holoio/v1/bench` (live endpoint, twice; saved snapshot).
- `/usr/bin/python3 /opt/holoio-bench/bench_lm_eval_runner.py lt-1 --suite ifeval --dry-run --limit 1` → after deps: `prompt_level_loose_acc` 0.0, 103.51 ms/item.
- `/usr/bin/python3 scripts/bench_lm_eval_runner_m11.py lt-1 --suite math_500 --dry-run --limit 1` → task `minerva_math500`, 500 docs, `exact_match` 0.0, 983.49 ms/item (works after mapping + math deps).
- `python3 /opt/bench/bench_state.py requeue-suite ifeval` and full `ifeval` run launched (real, no limit).
- Diagnosis dry runs for `gpqa_diamond`, `ruler`, `ifeval`, `math_500` with exact errors recorded in `results/m11_bench_evidence.json`.

## Test/evidence counts
- Harness dry-run/load checks: 5 suites diagnosed (2 fixed/working: ifeval, math_500; 3 still blocked: gpqa_diamond, ruler, supergpqa).
- Live bench rows: 85 total, 35 done before; `holoio_only=25`, `not_matched=15`, `harness_pending=45` at snapshot; `outside=0`. `ifeval` is now actively running/publishing (not yet counted done).
- Local tests run: 1 isolated bench_state temp-state test (`TEST_OK`); plus 5 real lm-eval task-load/dry-run checks (no mocks). Live ifeval publishing observed at 9 items/1 pass at end snapshot.

## Remaining gap (exact)
- 40 deferred own-repo/Docker suites still `harness_pending` (no official harness installed: HLE, AIME, HMMT, Omni-MATH, FrontierMath, evalplus HumanEval+/MBPP+, BigCodeBench, CRUXEval, LiveCodeBench, SWE-bench Verified/Pro/rebench, Aider Polyglot, Terminal-Bench, Agents on Rails, ARC-AGI-2, ZebraLogic, IFBench, NoLiMa, OpenAI MRCR, BFCL, tau2, GAIA, BrowseComp, WebArena, AppWorld, OSWorld, LiveBench, SimpleQA, FACTS Grounding, XSTest, OR-Bench, MedQA own, FinanceBench, MMMU, MathVista, ChartQA, DocVQA, Epoch chess puzzles).
- 4 remaining lm-eval pending rows with exact blockers:
  - `gpqa_diamond`: `Idavidrein/gpqa` is gated on HF Hub even with `/etc/holoio/keys/hf_token` (only README cached).
  - `ruler`: lm-eval RULER synthetic tasks require tokenizer/pretrained metadata; runner passes none.
  - `supergpqa`: not present in lm-eval 0.4.13 task index (14683 tasks); HF `m-a-p/SuperGPQA` is public/ungated → needs own/custom task harness.
  - `math_500`: fixed to `minerva_math500` and dry-run verified, but full 500-item run (~1s/item + state write overhead) not completed here.
- `ifeval` full 541-item run is slow (~15 s/item because `bench_state.py` rewrites ~19 MB `state.json`/`items.jsonl` per published item) and was still running at RESULT time.
- Outside/frontier cells remain 0; no frontier harnesses were run. General-suite scores for HoloIO-1 (5.25M byte protocol model) are near chance and are the honest first rows, not capability claims.
- No chi-1 SSH key exists on lt-1 (`Permission denied (publickey)`), so chi-1-side deployment could not be modified from this box; shared bench state on lt-1 was used.

## Live vs local/sim
- **Live**: `/holoio/v1/bench` endpoint snapshot; shared bench cycle `20261217T040000Z` state; `holoio-lm-eval-runner` and `holoio-bench-runner` services; real `ifeval` item publishing into live state; live runner file patch on lt-1.
- **Local/cwd**: fixed runner copy, evidence JSONs, RESULT.md.
- **Not done**: no frontier/outside model was scored; nothing marked `canonical=true`; no fake or simulated bench rows were inserted.
