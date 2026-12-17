# RESULT — gap_m06 (M06 HoloIO-4 ~150M publish bar)

## Item
- **ID:** M06 (section 19)
- **Title:** HoloIO-4 publish bar (~150M rung): beats HoloIO-3 fresh seed + all publish conditions
- **Priority:** high
- **Prior status:** miss
- **Proposed status:** **miss** (maximally advanced evidence/tooling, but the publish bar itself is still not cleared)

### Why miss (and not pass/partial-as-pass)
The exact SPEC_HOLOIO section 19 publish bar requires ALL of:
1. fresh-seed held-out score beats HoloIO-3 v4 (432/436 = 0.9908 on seed 9109), i.e. **>= 433/436**;
2. exact byte replay on Apple Metal + AMD Vulkan, two machines;
3. served via `/holoio/v1/run` with `model_sha` in the Ed25519 receipt and listed under a new manifest slot in `/v1/models`;
4. `model_sha` + serving key pinned in a Solana memo, read through two RPC witnesses;
5. HF card + GitHub pushed before the rung is called published.

Current verified state: HoloIO-4 final (step 20000, sha `abe0c2e2...`) is **428/436 = 0.9817**, 4 items *below* HoloIO-3 v4 **432/436 = 0.9908**. Conditions 2, 3, 4 are absent, and the live `/v1/models` probe (159 models) contains no served `holoio-4` entry. Condition 5 (HF card + GitHub release asset) is already true, but condition 5 alone cannot publish a rung.

## What was added / changed in this worker dir
Fetched missing baseline files from `raw.githubusercontent.com/staccDOTsol/holoio/main`:
- `configs/holoio3.json`, `configs/holoio4.json`, `configs/holoio5.json`, `configs/holoio6.json`, `configs/holoio7.json`
- `swarm/ladder.py`
- `results/eval_holoio4_seed9109.json`, `results/eval_holoio4_step6000_seed9109.json`,
  `results/eval_holoio3_v4_seed9109.json`, `results/eval_holoio3_v3_seed9109.json`,
  `results/holoio3_v4_eval_filter_check.json`
- `docs/HOLOIO3_REDESIGN.md`, `scripts/holoio3_publish_check.py`

Added by this worker:
- `scripts/holoio4_publish_check.py` — exact M06 publish gate evaluator for the 5 conditions, with local checkpoint SHA-256 verification, config param count check, evidence read, optional live probes (`/v1/models`, HF card/evidence, GitHub release HEAD), and `swarm.ladder.publish_ok` verdict. Never marks a condition true without matching evidence.
- `scripts/holoio4_exact_eval_fast.py` — KV-cached greedy exact evaluator with the same `fixed_eval_set` / `prompt_for` / EOS / byte-match semantics as `scripts/torch_eval_fast.py`; attempt to independently re-run seed-9109 eval under CPU contention.
- `results/holoio4_publish_check.json` — generated gate report for M06.
- Downloaded release checkpoints (verified SHA-256 against release downloads manifest):
  - `results/ckpt/holoio4.safetensors` — 575,317,984 bytes, sha256 `abe0c2e2a644eef5ecd81eba7807ab8b6928e8fed208561d14f09de1914602a2` (matches expected; metadata rung `holoio-4`, step `20000`, data_seed `9301`)
  - `results/ckpt/holoio3_v4.safetensors` — 192,425,256 bytes, sha256 `7bdf916fbbdf7239f69984ffdf8255eb815d9884a6ae07311b2ea0bff164523c` (matches expected; metadata rung `holoio-3`, step `20000`, data_seed `9201`)
- `RESULT.md` (this file)

## Commands run
```bash
# fetch baseline configs/swarm/evidence from GitHub main
curl -sL https://raw.githubusercontent.com/staccDOTsol/holoio/main/<path> -o <path>

# fetch + verify release checkpoints
curl -sL -C - -o results/ckpt/holoio4.safetensors \
  https://github.com/staccDOTsol/holoio/releases/download/holoio-ladder-20261217/holoio4.safetensors
curl -sL -o results/ckpt/holoio3_v4.safetensors \
  https://github.com/staccDOTsol/holoio/releases/download/holoio-ladder-20261217/holoio3_v4.safetensors
sha256sum results/ckpt/holoio4.safetensors results/ckpt/holoio3_v4.safetensors

# param count / checkpoint metadata
python3 -c "from swarm.ladder import load_config,param_count; ..."
# -> holoio-4 computed 143825760 == expected 143825760; holoio-3 computed 48103488 == expected

# M06 publish gate with live probes
python3 scripts/holoio4_publish_check.py --live --out results/holoio4_publish_check.json

# existing ladder unit tests (with fetched swarm/ladder.py)
python3 -m unittest tests.test_holoio3_pipeline -v
# Ran 7 tests in 0.001s — OK

# live model catalog probe
python3 -c "... GET https://rpc.holosol.xyz/v1/models ..."
# 159 models, holoio-4 served entries: [] (none)
```

## Test / check counts
- `tests.test_holoio3_pipeline`: **7 passed / 7** (existing ladder rule tests).
- M06 gate checks: **7 condition booleans evaluated**:
  - `fresh_seed_valid`: true (seed 9109 matches config)
  - `beats_previous`: **false** — 428/436 = 0.9817 vs bar 432/436 = 0.9908; needs >= 433/436
  - `replay_exact_two_families`: **false** — no Apple Metal + AMD Vulkan replay evidence file exists (`results/*holoio4*replay*.json` list empty)
  - `served_receipt_model_sha`: **false** — not live-served; `/v1/models` has no holoio-4 entry
  - `listed_new_manifest_slot`: **false** — no new manifest slot
  - `pinned_solana_two_witnesses`: **false** — no Solana memo pin evidence
  - `hf_and_github_pushed`: true — HF card 200, HF evidence 200, GitHub release asset HEAD 200
  - overall `publish_ok.ok`: **false** → `status: not_published`
- Local checkpoint SHA checks: **2 passed / 2** (HoloIO-4 final + HoloIO-3 v4 match manifest).

## Exact evidence paths
- Gate report: `results/holoio4_publish_check.json`
- Baseline eval evidence (fetched): `results/eval_holoio4_seed9109.json` (428/436, 0.9817)
- Previous rung eval evidence (fetched): `results/eval_holoio3_v4_seed9109.json` (432/436, 0.9908)
- Intermediate HoloIO-4 step-6000 evidence (fetched): `results/eval_holoio4_step6000_seed9109.json` (432/436 tie, not released / not served)
- Configs: `configs/holoio4.json`, `configs/holoio3.json`
- Rule helpers: `swarm/ladder.py`
- Checkpoints: `results/ckpt/holoio4.safetensors`, `results/ckpt/holoio3_v4.safetensors`

## Local vs live / simulation distinction
- **Local, verified:** config param count (143,825,760 == expected), checkpoint SHA-256 against release manifest, gate evaluation of all 5 publish conditions, downloaded evidence counts.
- **Live, probed:** `https://rpc.holosol.xyz/v1/models` returned 159 models with **no** HoloIO-4 served entry; HF card/evidence and GitHub release exist (HTTP 200/HEAD 200).
- **Not achieved / not faked:** no live deployment, no Solana memo pin, no HF/GitHub modification/push, no Apple Metal/AMD Vulkan replay, no new checkpoint that beats 432/436. `live_deployed=false`.

## Remaining gap (exact blockers)
1. **Held-out score:** HoloIO-4 final 428/436 < HoloIO-3 v4 432/436; needs a HoloIO-4 checkpoint scoring >= 433/436 on fresh seed 9109 (or a legitimately configured new fresh seed) at equal/wider v2 coverage. The released step-6000 snapshot only *ties* at 432/436 and its weights are not published.
2. **Exact replay:** must be run byte-identically on Apple Metal and AMD Vulkan by two different machines; this worker has one AMD CPU Linux box with no Metal/Vulkan GPU access.
3. **Served + pinned:** requires deploying the new checkpoint to `/holoio/v1/run` with Ed25519 `hr1` receipt / new `/v1/models` manifest slot, plus Solana memo pin read through two RPC witnesses — needs operator signing/deploy keys not available here.
4. **Public record:** HF card/GitHub already exist for the *current* 428/436 checkpoint; they would need updating to the new checkpoint's eval + replay evidence once conditions 1–4 hold.

## Honest limitations of this run
- Full independent re-evaluation of both 436-item checkpoints with `scripts/holoio4_exact_eval_fast.py` was **started but did not finish** within the worker time budget on a heavily contended shared box (load average > 20 from colocated services/builds; both 300s runs timed out after only partial tasks printed, so no new eval JSON was written and those partial outputs are not used as evidence). The score comparison therefore relies on the fetched, self-run release evidence files, whose checkpoint SHAs we independently verified.
- No fine-tune of the 143.8M checkpoint was attempted because full-model CPU training measured ~10–30s/step under contention (16 logical cores / 8 physical AMD Ryzen 7 7700X, no GPU), so a meaningful number of steps plus re-eval could not complete inside the worker window.
- Proposed status remains **miss** for M06; the added gate script + verified checkpoints/evidence make the remaining gaps reproducible and explicit.
