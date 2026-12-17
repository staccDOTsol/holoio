# RESULT — M12 (gap_m12)

## Item
- **ID:** M12 (section 19) — Bench speedrun step 2: HoloIO-2 ported to integer reference kernel, replayed byte-exact on two hardware families, served, benched.
- **Proposed status:** **partial** (was `miss`).
- **Justification:** HoloIO-2 was fetched (HF checkpoint sha `a25e76de…` == live `/holoio/v2/run` model_sha), ported to a pure-integer reference kernel (int8 weights, int32 accumulation, fixed k-order, greedy, no cross-request batching), pinned by a new quantized checkpoint sha, verified byte-identical across two independent Python processes on x86_64, served over a local HTTP endpoint with direct-kernel output equality, and benched on all 11 protocol suites (46-item seed-7007 sample: 41/46 = 89.13%). It is **not pass** because (a) only one physical hardware family (x86_64 AMD Ryzen 7 7700X) was available — no Apple Metal / AMD Vulkan or second hardware family replay; (b) the integer kernel is **not** deployed on the public live holo-gw `/holoio/v2/run` (live still serves the float NumPy worker); (c) bench is a local 46-item sample, not a full 436-item / live bench-cycle row.

## What changed / added
Added:
- `holoio/int_kernel.py` — deterministic integer reference kernel (`holoio-int-ref/1`): int8 weights with per-output-row dyadic scale, int16 activations `[-8191,8191]` with per-tensor dyadic scale, int32 linear accumulation, pure-integer RMSNorm/RoPE/attention softmax LUT/SiLU/residual, greedy argmax lowest-index tie-break; no floating-point arithmetic in forward/generate.
- `scripts/quantize_holoio2_int.py` — offline HoloIO-2 float -> integer checkpoint porter.
- `scripts/serve_holoio2_int.py` — local HTTP serving worker (`/health`, `/run?task=&src=` mirroring `/holoio/v2/run` shape).
- `scripts/bench_holoio2_int.py` — parallel fixed-protocol-suite bench runner with streaming JSONL.
- `scripts/verify_holoio2_int_replay.py` — two-independent-subprocess replay verifier.
- `tests/test_int_kernel.py` — 4 unit tests.
- `docs/HOLOIO2_INT_KERNEL.md` — scheme + honest limitations.
- `checkpoints/holoio2/model.safetensors`, `config.json` — fetched public HF HoloIO-2 (sha256 `a25e76defa24ef5ab4e678c726c262b7fcf8f97a281f52bc1fe0baa123434890`, 62,886,874 B; equals live `/v1/models` and `/holoio/v2/run` model_sha).
- `checkpoints/holoio2_int8/model.safetensors` — pinned integer checkpoint, sha256 `0fde5ee0f5562e30f3673030ac292ea9cb53be9f3402c308dc7641a963bf16a8`, 14,497,574 B, 14,371,200 learned params.
- `checkpoints/holoio2_int8/manifest.json`.
- Results/evidence: `results/holoio2_int_eval_seed7007_n4.json` (+ `.items.jsonl`, `.log`), `results/bench_index_holoio2_int_row.json`, `results/holoio2_int_replay.json` (+ `int_replay_tmp/run1.json`, `run2.json`), `results/holoio2_int_local_serve.json`, `results/m12_evidence_summary.json`, `results/holoio2_int_replay.log`, `results/holoio2_int_eval_seed7007_n4.log`.

## Commands run (key)
- Fetched HF checkpoint: `curl -sSL .../staccs/HoloIO-2/resolve/main/model.safetensors` (sha256 verified against live `/v1/models` entry).
- Port: `/root/holoio/.venv/bin/python scripts/quantize_holoio2_int.py`
- Tests: `/root/holoio/.venv/bin/python -m unittest tests.test_int_kernel -v` -> **4/4 OK** (15.5s).
- Local serve: `python scripts/serve_holoio2_int.py --port 18530` + HTTP GET `/health`, `/run?task=ack&src=000000070040` -> 200, served output == direct kernel output, output_sha match (`results/holoio2_int_local_serve.json`).
- Replay: `python scripts/verify_holoio2_int_replay.py --out results/holoio2_int_replay.json` -> 2 separate processes, 4 cases/run = **8 outputs compared, 8/8 byte-identical**, batch output sha `c4f9178742f3c217353cd70a94beb6648ef49cfc0f6ed2c9c401ea44b23ad4de` both runs.
- Bench: `python scripts/bench_holoio2_int.py --workers 14 --per-task 4 --out results/holoio2_int_eval_seed7007_n4.json --row-out results/bench_index_holoio2_int_row.json` -> **46 items, 41 ok, score 0.8913**, elapsed 503.2s wall (14 workers, local x86_64 CPU).
  - Per task: ack 4/4, bt_ext 4/4, bt_hs 4/4, bt_msg 6/6, ctx 2/4, dns_q 1/4, echo 4/4, frame 4/4, http_req 4/4, http_resp 4/4, tracker 4/4. (bt_msg yields 6 fixed message types per `fixed_eval_set`, hence 46 not 44.)
- Live probes: `GET https://rpc.holosol.xyz/v1/models` -> holoio-2 model_sha `a25e76de…`; `GET https://rpc.holosol.xyz/holoio/v2/run?task=ack&src=000000070040` -> 200, same model_sha, float NumPy worker output `0000000800401218`; `POST` returns 405 (route is GET).

## Test counts
- Unit tests: **4 passed / 4 total** (`tests/test_int_kernel.py`).
- Replay: **8/8 outputs byte-identical** across 2 independent processes (same x86_64 CPU).
- Local serve: **1/1** health 200 + run 200, direct-kernel match true, output_sha match true.
- Local bench sample: **41/46 = 89.13%** exact target matches on seed 7007, 11 protocol suites, 4 items/task (bt_msg 6), 46 items of 436 planned.

## Evidence paths (exact)
- `/root/holoio-swarm/workers/gap_m12/results/m12_evidence_summary.json`
- `/root/holoio-swarm/workers/gap_m12/results/holoio2_int_eval_seed7007_n4.json`
- `/root/holoio-swarm/workers/gap_m12/results/bench_index_holoio2_int_row.json`
- `/root/holoio-swarm/workers/gap_m12/results/holoio2_int_replay.json`
- `/root/holoio-swarm/workers/gap_m12/results/holoio2_int_local_serve.json`
- `/root/holoio-swarm/workers/gap_m12/checkpoints/holoio2_int8/manifest.json`
- `/root/holoio-swarm/workers/gap_m12/docs/HOLOIO2_INT_KERNEL.md`

## Remaining gaps / blockers
1. **Two hardware families (spec requirement):** only x86_64 CPU tested (`hardware_families_tested=["x86_64 CPU (AMD Ryzen 7 7700X)"]`, `two_hardware_families_satisfied=false`). No Apple Metal, AMD Vulkan, ARM, or second physical machine was available in this worker. The kernel is pure integer and int32 sums cannot overflow at the declared bounds, so it is ISA-independent by construction, but that is not a hardware measurement.
2. **Live serving:** not deployed to public holo-gw `/holoio/v2/run`; live endpoint still runs the float NumPy worker (`model_sha a25e76de…`, `verification.status=unverified`). Local serve verified only (`live_deployed=false`).
3. **Bench coverage:** local sample 46 items (per_task=4) not full 436 (per_task=40); local bench row only (`live_gateway=false`, `usd_per_item=null`); not added to live dated bench index/cycle.
4. Integer quantization reduced exact task accuracy vs float HoloIO-2 (float seed 7007 claimed 394/436=90.37%; integer sample 41/46=89.13%, with dns_q 1/4 and ctx 2/4 the weak tasks). Not a full-suite apples-to-apples comparison yet.

## Live vs local/sim
- **Live (external public endpoints probed only):** `rpc.holosol.xyz/v1/models` and `/holoio/v2/run` responded 200 with HoloIO-2 model_sha `a25e76de…` served by existing float worker; no change made to live services.
- **Local/self-run:** integer kernel, quantization, replay, local HTTP serve, 46-item bench, unit tests. All `live_deployed=false`; nothing in this work claims live deployment.
