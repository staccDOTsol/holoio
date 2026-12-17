# HoloIO-3 training redesign (after step-2500 eval)

## What failed
- Step-2500 checkpoint (`results/holoio3_step2500.safetensors`) scored **335/436 = 76.83%** on fresh seed 8008 vs HoloIO-2 baseline **394/436 = 90.37%** (`results/eval_holoio3_step2500_seed8008.json`).
- Training loss reached ~0.03 by step 2600 (loss 5.8 → 0.2 in 820 steps): fast memorization of the fixed synthetic corpus distribution, not generalization.
- RunPod pod `jqa3cnepcz8p7c` terminated per rule; do not resume this run or spend more steps on the same data. (~$2.40 total spent.)

## Data redesign before next run
1. **Held-out-clean split:** eval seeds 7007/8008/3003 never enter training. Generate train shards with separate seeds; hold out task-family/length boundary cases; publish exact item hashes for train vs eval (`seed8008_vs_seed7007.json` proves the 7007/8008 item sets differ: 860/872 items differ, 1 overlap).
2. **Harder task mix:** raise weak-family share (`ctx`, `dns_q`) and add harder length/edge distributions; add new exact verifiable families from the public exact benchmark (`citation_grounding`, `structured_output`, `short_math`) in proportions that stop the model collapsing to short answers.
3. **Fresh data every step:** deterministic shard generator with a moving data seed / larger unique sample space; cap epochs per example so no train example is seen excessively many times (track example-seen histogram).
4. **Early checkpoint gate:** score checkpoints every 1000 steps on a validation seed NOT used for final eval (e.g., seed 8111); if validation does not exceed random/low baseline by step 2500, stop the run and change data/mix instead of extending steps.
5. **Same-seed publish bar:** final eval is seed 8008 on both Mac (apple_metal) and AMD (amd_vulkan); must beat HoloIO-2 394/436 = 90.37% and replay identical bytes (timeout retry allowed only if retry bytes match). Publish only after both.
6. **Compute rule:** RunPod/Cherry GPU trains only; eval/replay on Mac+AMD; record spend against half-RunPod/half-Cherry budget policy.

## Status
- Old run stopped; no published HoloIO-3 checkpoint.
- Re-run is blocked on redesigned data pipeline + fixed AMD specialist Python env (transformers/peft import failure).
