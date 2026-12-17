# G15 — Every answer replayable byte-exact (serve more, exact only)

**Worker:** gap_g15  
**Proposed status:** **partial** (substantially advanced, not closed)  
**Live deployment:** none (`live_deployed=false`; only read-only probes of the existing live endpoint)

## Why partial (justification)

Closed/advanced in this worker:
- Recovered and pinned the missing HoloIO-2 checkpoint from HF (`staccs/HoloIO-2`,
  `model.safetensors` sha256 `a25e76defa24ef5ab4e678c726c262b7fcf8f97a281f52bc1fe0baa123434890`,
  identical to the live `/holoio/v2/run` receipt `model_sha`).
- Independently re-measured the previously unverified HoloIO-2 claims from the pinned
  checkpoint: seed 7007 **394/436 = 0.9037**, seed 3003 **391/436 = 0.8968** (exact match to
  both published totals).
- Distinguished replay exactness from answer correctness: the older mac1/mac2 stress JSONs
  report 304/320 for *target accuracy*, but mac1 and mac2 agree per task on every level and all
  mismatch outputs have identical bytes on both machines (set-equal).
- Built a stranger-runnable live verifier `scripts/verify_holoio2.py` that checks the HF-pinned
  model sha, the `hr1` Ed25519 receipt under the Solana-memo-pinned key via two independent
  public RPC witnesses, body/input/output hashes, finalized slot, and replays the returned bytes
  locally greedy one request at a time. Live result: **22/22 byte-exact replay, 22/22 receipts
  valid, 0 transport retries, 0 mismatches** (plus an 11-case smoke run 11/11).
- Implemented the SPEC §19 deterministic integer reference kernel (`holoio/refkernel.py`):
  int8 per-row weights, int32 accumulation, fixed-point integer activations/nonlinearities,
  baked integer RoPE/exp tables, greedy decode, no batching, canonical deterministic artifact
  writer. Pinned int8 artifacts were produced for HoloIO-1 and HoloIO-2 and verified:
  re-quantization reproduces the exact artifact sha; vectorized vs independent scalar
  pure-Python implementation are bit-identical; explicit int32 vs exact-integer GEMM paths are
  bit-identical; integer kernel bytes == float NumPy bytes on 7/7 HoloIO-1 tasks and 11/11
  HoloIO-2 tasks (same 11 cases where live == float, so live == integer kernel transitively).

Still not closed:
- **Only one hardware family (x86_64 Linux, `holosol-chi-1`) was available.** SPEC §19 rule 2
  requires two hardware families (e.g. Apple Metal + AMD Vulkan or x86); no Mac/AMD host was
  present in this worker, so the two-hardware-family replay rung is not satisfied.
- The integer kernel artifact is **not deployed live**; `/holoio/v2/run` still serves the float
  NumPy backend and its receipt says `verification.status="unverified"`. A direct
  `--kernel ref` live verification run was attempted but the live endpoint timed out during
  that window (ack > 25 s, verifier timeout 120 s); the transitive equality above is the
  evidence instead.
- The live backend host was not proven to be a physically separate machine from
  `holosol-chi-1` (read-only probe only); no outside third party has re-run the verifier yet.
- Solana memo `4PQxcE6…` pins the HoloIO-1 key + HoloIO-1 `model_sha`; HoloIO-2 `model_sha` is
  pinned by the HF LFS oid, not by a Solana memo. Receipt slots observed 3–253 s (and once
  ~370 s in a manual probe) behind chain head; all were <= finalized head on both RPC witnesses.
  Also `rpc.holosol.xyz` Solana RPC now returns HTTP 402 without x402 payment, so two public
  Solana RPC witnesses were used.
- HoloIO-3 (`7bdf916f…`, 192 MB) and HoloIO-4 (`abe0c2e2…`, 575 MB) checkpoints exist on HF but
  were not re-measured, ported or replayed here.
- Qwen3.5-0.8B / Qwen4 specialists are not exact-kernel replay.
- The full 436-item eval was run for the float backend on both seeds, not for the int8 kernel
  (int8 kernel tested on 7 H1 + 11 H2 task cases and synthetic unit tests, plus 5 int32-mode
  cases per model).

## Files added / changed

Added (no existing source files were modified):
- `holoio/refkernel.py` — deterministic integer reference kernel + quantizer + canonical
  safetensors writer (`holoio/refkernel/1`).
- `tests/test_refkernel_exact.py` — 7 unit tests incl. independent scalar reference.
- `scripts/verify_holoio2.py` — public live byte-exact replay verifier for `/holoio/v2/run`
  (`--kernel float|ref`), two-witness Solana pin, retry rule.
- `scripts/eval_holoio2_numpy.py` — parallel NumPy eval (float or ref kernel) with per-case
  output hashes.
- `scripts/g15_refkernel_local_evidence.py` — local reproducibility/parity evidence runner.
- `docs/G15_EXACT_REPLAY.md` — full write-up, spec mapping, commands, remaining gaps.
- Evidence artifacts:
  - `results/g15/HoloIO-2.safetensors` (HF-pinned base, 62,886,874 B)
  - `results/g15/HoloIO-1-int8-ref.safetensors` (sha `0274effa…002994`)
  - `results/g15/HoloIO-2-int8-ref.safetensors` (sha `7faff564…8f3f1f`)
  - `results/g15/eval_holoio2_seed7007_numpy.json` (394/436)
  - `results/g15/eval_holoio2_seed3003_numpy.json` (391/436)
  - `results/g15/holoio2_live_replay.json` (22/22 live exact, 22/22 receipts)
  - `results/g15/holoio2_live_replay_smoke.json` (11/11 live exact, 11/11 receipts)
  - `results/g15/refkernel_local_replay.json` (kernel parity/reproducibility)
  - logs: `results/g15/verify_holoio2_run.log`, `eval_7007.log`, `eval_3003.log`,
    `refkernel_local.log`

## Commands run (exact)

```bash
# tests
OPENBLAS_NUM_THREADS=1 /root/holoio/.venv/bin/python -m unittest tests.test_refkernel_exact -v

# local integer-kernel reproducibility + parity evidence
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 /root/holoio/.venv/bin/python scripts/g15_refkernel_local_evidence.py \
  --out results/g15/refkernel_local_replay.json

# re-measure HoloIO-2 accuracy from HF-pinned checkpoint
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 /root/holoio/.venv/bin/python \
  scripts/eval_holoio2_numpy.py --checkpoint results/g15/HoloIO-2.safetensors \
  --seed 7007 --per-task 40 --workers 12 --out results/g15/eval_holoio2_seed7007_numpy.json
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 /root/holoio/.venv/bin/python \
  scripts/eval_holoio2_numpy.py --checkpoint results/g15/HoloIO-2.safetensors \
  --seed 3003 --per-task 40 --workers 10 --out results/g15/eval_holoio2_seed3003_numpy.json

# live /holoio/v2/run byte-exact replay + receipt verification
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 /root/holoio/.venv/bin/python scripts/verify_holoio2.py \
  --checkpoint results/g15/HoloIO-2.safetensors --cases-per-task 1 --seed 15015 \
  --out results/g15/holoio2_live_replay_smoke.json
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 /root/holoio/.venv/bin/python scripts/verify_holoio2.py \
  --checkpoint results/g15/HoloIO-2.safetensors --cases-per-task 2 --seed 15015 \
  --out results/g15/holoio2_live_replay.json
# attempted (aborted: live endpoint timeout under load, no JSON produced):
#   scripts/verify_holoio2.py --kernel ref --ref-artifact results/g15/HoloIO-2-int8-ref.safetensors ...
```

## Test counts

- `tests.test_refkernel_exact`: **7/7 pass** (deterministic quantize sha; schema; int32 vs
  exact-GEMM matmul equality; full-forward blas==int32; vectorized==independent scalar
  implementation; repeat/fresh-instance replay; round-shift parity).
- `refkernel_local_replay.json`: HoloIO-1 **7/7** ref==float, **7/7** repeat, **5/5** int32
  mode, **7/7** ref==target; HoloIO-2 **11/11** ref==float, **11/11** repeat, **5/5** int32
  mode, **10/11** ref==target; re-quantize sha match for both artifacts.
- `holoio2_live_replay.json`: **22/22** live exact, **22/22** receipt valid, 0 retries,
  0 transport failures, 0 replay mismatches, target_exact 20/22.
- `holoio2_live_replay_smoke.json`: **11/11** live exact, **11/11** receipt valid, target 10/11.
- `eval_holoio2_seed7007_numpy.json`: **394/436 = 0.9037**.
- `eval_holoio2_seed3003_numpy.json`: **391/436 = 0.8968**.
- Stress reanalysis: old mac1/mac2 `stress_holoio2_*.json` per-task dicts equal on all 5
  concurrency levels; mismatch sample sets equal; totals 304/320 both.

## Live vs local/sim

- **Live (read-only probed, not deployed):** `GET https://rpc.holosol.xyz/holoio/v2/run`,
  `/holoio/v1/pubkey`, `/holoio/v1/run`, `https://huggingface.co/api/models/staccs/HoloIO-2`,
  Solana public RPC `getTransaction/getSlot/getBlockTime`. Live receipts verified against
  Solana-memo-pinned key. No live code/data was deployed or changed; receipts still report
  `verification.status="unverified"`.
- **Local:** HF-pinned HoloIO-2 checkpoint download/verification; NumPy eval; integer reference
  kernel implementation, quantization, local parity and unit tests; local live-replay
  comparison of returned bytes.
- **Sim/synthetic:** only the small synthetic HOLOIO config used inside
  `tests/test_refkernel_exact.py`; no simulated results are reported as live.

## Remaining gap (exact)

Two-hardware-family byte-exact replay of an integer-kernel-served model (Mac Metal + AMD Vulkan
or x86) is not done; the integer kernel artifact is not served live; HoloIO-3/4 and Qwen
specialist exact-kernel replay remain undone; an outside third party has not yet independently
re-executed the new verifier/evidence; full 436-item int8-kernel eval not run.
