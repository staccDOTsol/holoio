# Qwen4 15-category specialist fleet

Goal: 15 distinct specialist categories for Qwen4-35B-A3B alongside the 15
Qwen3.5-0.8B specialists, served live and registered through the dynamic
availability registry (30 specialist entries total).

## Pipeline

- Base: `Qwen/Qwen4-35B-A3B` (bf16, 2x NVIDIA RTX PRO 6000 Blackwell 94GB).
- Training: `scripts/train_qwen4_specialists.py`, PEFT LoRA r=8 alpha=16 on
  attention (linear_attn + self_attn) and shared-expert linear modules (360
  target modules, 11.45M trainable params per adapter), 140 steps, batch 4,
  lr 2e-4, train_n=200, eval_n=10, max_new=12, exact-match base vs after.
- Real activations via transformers 5.27 with `USE_HUB_KERNELS=0` and a torch
  2.8 device-property compatibility shim (`memory_clock_rate`/`memory_bus_width`).
- Memory: `device_map="auto"` with `max_memory` 88GiB per GPU, 0 CPU.
- Serving: `scripts/serve_qwen4_specialists.py` loads base once + all PEFT
  adapters; exposes ladder-compatible `/health`, `/models`, `/specialists`,
  `POST /specialist`, `POST /route`; registry probes `/models` and registers
  `qwen4-35b-a3b/<category>` entries.

## Results (self-run, canonical false)

Training progress: 9/15 completed before OOM on category 10; remaining 6
restarted with batch 2 + gc/empty_cache between categories.

| Category | Base | After | Improved |
|---|---:|---:|---|
| reasoning-decision | 0.0 | 1.0 | yes |
| coding | 0.0 | 0.9 | yes |
| structured-output | 0.0 | 0.7 | yes |
| science-medical | 0.0 | 1.0 | yes |
| security | 0.0 | 1.0 | yes |
| language | 0.0 | 1.0 | yes |
| crypto | 0.0 | 1.0 | yes |
| finance | 0.0 | 1.0 | yes |
| agent-harness | 0.0 | 1.0 | yes |
| knowledge-citation | pending | pending | pending |
| alignment-research | pending | pending | pending |
| creative-style | pending | pending | pending |
| legal | pending | pending | pending |
| multimodal | pending | pending | pending |
| retrieval-embedding | pending | pending | pending |

## Serving / registry

- 2-GPU pod id `ntbpoovu0bv5o9`; server runs after training completes on port
  19123; registry sources add `https://ntbpoovu0bv5o9-19123.proxy.runpod.net`.
- Expected registry totals: 22 base/chat models + 15 Qwen3.5 specialists + 15
  Qwen4 specialists = 30 specialist entries (37 model entries).
- aichat Auto prefers Qwen4 specialist entries when live, while Arrow routing
  (two-hop Ridge + GenKnowSub token-max Arrow on serve-b) selects the category.
