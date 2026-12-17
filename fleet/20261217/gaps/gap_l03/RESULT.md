# RESULT — gap_l03 / SPEC L03

**Item:** L03 (section 1) — Specialist lane: fleets trained per base on verified Holosol traffic (not just synthetic/public)  
**Proposed status:** `partial` (advanced from `miss`; real verified live traffic + real trained LoRA fleet + real evidence, but not live-deployed and existing Qwen fleets not retrained)

## Justification

The original gap was "No fleet trained on real verified Holosol traffic; w49 is synthetic machinery only (real_score=false, live_deployed=false)." That specific gap is now closed locally with real evidence:

- Captured **180 real live HoloSol calls** to `https://rpc.holosol.xyz/holoio/v1/run` (6 exact-codec protocol families × 30) with Ed25519 `hr1` receipts (`slots 482780386..482780465`).
- Independently verified every receipt signature against live `/holoio/v1/pubkey`, body/input/output hashes, pinned live `model_sha`, and **byte-exact local replay** on the real local HoloIO-1 checkpoint (`model.safetensors` sha `4cad7640…`, same sha as live `model_sha`). 180/180 verified.
- Gated records with verification as the only truth (`payment_ignored_as_truth=true`): 180 input -> 170 verified kept, 10 duplicate dropped, 0 paid-but-wrong in train; binary hex completions are not mangled by PII regexes.
- Split per domain by finalized slot (earlier train / later held-out, disjoint; 8 held-out each).
- Trained **6 real rank-4 LoRA specialists** on the real HoloIO-1 base (real PyTorch gradients; q_proj/v_proj; 12 modules, 24,576 adapter params each, 147,456 total), saved real adapter safetensors, verified base weights unchanged and adapter reload hashes.
- Held-out eval: base exact 48/48 (100%), adapter exact 48/48 (100%); CE improved 6/6 (mean +40.43% relative) — no exact improvement because the HoloIO-1 base is already exact on these protocol families.
- Arrow fingerprints computed from saved adapter weights (top right singular vector of B@A, 12 modules each) and recomputed in tests.

**Why `partial`, not `pass`:** the new fleet is local only (`live_deployed=false`, not in the live registry/hfindex, no non-trainer rerun/listing); the existing 30 live Qwen specialists remain on synthetic/public data and were not retrained (real Qwen base weights unavailable in this worker); traffic is self-generated opt-in live traffic rather than organic third-party capture. `real_score=true` is scoped to live-verified HoloIO-1 protocol families, not a frontier/general score.

## Live vs local distinction

- **Live:** 180 signed `hr1` receipts fetched live from `rpc.holosol.xyz/holoio/v1/run`; live `/holoio/v1/pubkey`; live `/v1/models` snapshot (159 models, 36 qwen3.5-0.8b entries, 15 qwen4-35b-a3b entries; new adapters absent).
- **Local:** gating/splitting, real base weights (`model.safetensors`), LoRA training, adapter safetensors, held-out eval, Arrow fingerprints, evidence JSON.
- **Not live/deployed:** `live_deployed=false`; no live endpoint modified, no upload/claim/listing posted.

## Files added/changed

- Added `swarm/__init__.py`
- Added `swarm/verified_traffic.py` — hr1 verify, verify-only gate, PII handling, later-slot split, Arrow fingerprinting.
- Added `scripts/train_specialists_verified_traffic.py` — live capture + independent replay + real LoRA training/eval + evidence writer.
- Added `tests/test_specialists_verified_traffic.py` — 13 tests (shared venv, no torch needed).
- Added `docs/SPECIALISTS_VERIFIED_TRAFFIC.md`
- Added `results/verified_holosol_traffic_live.jsonl` (180 live signed records)
- Added `results/specialists_verified_traffic_real.json` (real evidence, `all_checks_true=true`)
- Added `results/verified_specialists_adapters/holoio1__{echo,frame,ack,tracker,bt_hs,bt_msg}.safetensors` (6 real LoRA adapters)
- Added `results/live_specialists_registry_snapshot.json`
- Added `RESULT.md` (this file)

## Commands run

```bash
# full live capture + verification + real training (system python has torch 2.15.0)
/usr/bin/python3 scripts/train_specialists_verified_traffic.py \
  --n-per-task 30 --heldout-per-domain 8 --steps 24 --lr 1e-3 --rank 4

# re-gate/re-train from cached live capture after PII-scope fix
/usr/bin/python3 scripts/train_specialists_verified_traffic.py --reuse-capture --steps 24 --lr 1e-3 --rank 4

# tests in shared venv (no torch)
/root/holoio/.venv/bin/python -m unittest tests.test_specialists_verified_traffic -v
```

Live capture verification log showed `live_ok 180/180` (elapsed ~59s capture+replay). Final run exit 0.

## Test counts

- `tests/test_specialists_verified_traffic.py`: **13 tests, 13 passed** in shared venv (`/root/holoio/.venv/bin/python`), ~30s.
- Evidence checks: `all_checks_true=true` with 12 explicit checks all true.
- Live records verified/replayed: **180/180**.
- Gating counts: 180 input -> 170 verified kept, 10 duplicate dropped, 0 dropped unverified/failed/opt-out/base-mismatch/invalid-receipt, 0 paid-but-wrong in train, PII email=0 phone=0.
- Fleet: **6 specialists**, 6 domains, 24,576 adapter params each (147,456 total), 8 held-out per domain, CE improved **6/6** (mean 40.43%), exact base 48/48 and adapter 48/48.

## Exact evidence paths

- `results/specialists_verified_traffic_real.json`
- `results/verified_holosol_traffic_live.jsonl`
- `results/verified_specialists_adapters/holoio1__echo.safetensors`
- `results/verified_specialists_adapters/holoio1__frame.safetensors`
- `results/verified_specialists_adapters/holoio1__ack.safetensors`
- `results/verified_specialists_adapters/holoio1__tracker.safetensors`
- `results/verified_specialists_adapters/holoio1__bt_hs.safetensors`
- `results/verified_specialists_adapters/holoio1__bt_msg.safetensors`
- `results/live_specialists_registry_snapshot.json`
- `docs/SPECIALISTS_VERIFIED_TRAFFIC.md`
- `tests/test_specialists_verified_traffic.py`

## Remaining gap / blockers

1. **Live deployment/listing not done:** adapters not uploaded to hfindex/registry or wired into serving; no signed cairn claim or non-trainer rerun/listing. `live_deployed=false`.
2. **Existing 30 live Qwen specialists not retrained:** their real Qwen3.5-0.8B / Qwen4-35B-A3B base weights/adapters were not loaded; only the published HoloIO-1 base (real local weights) was trained.
3. **Traffic provenance:** captured traffic is opt-in self-generated protocol prompts to the live public endpoint, not organic third-party user traffic; no public opt-in external capture slice exists.
4. **Exact-improvement ceiling:** HoloIO-1 base is already exact on the 6 protocol families, so specialists show CE improvement and exact parity only; they are not beat-base listing candidates on that benchmark.
5. **Fingerprinting:** GenKnowSub general-adapter subtraction not applied.
6. **v2 tasks observation:** live `/holoio/v1/run` serves dns_q/http_req/http_resp/bt_ext with reference-correct bytes, but local HoloIO-1 replay differed there; excluded pending explanation.
