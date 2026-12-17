# Live per-pool semantic diversity monitor (AC2)

Public endpoint: `GET https://rpc.holosol.xyz/holoio/v1/diversity`
Served by `holowire-registry.service` on lt-1/chi-1 with hr1 Ed25519 receipt.

## What it monitors

- Per-pool training texts from the deterministic hfindex category generators for registered specialist base pools:
  - `qwen3.5-0.8b-specialists`: `Qwen/Qwen3.5-0.8B`, seeds 8401/8402/8403, 18 categories, 4 samples/category/seed (216 texts).
  - `qwen4-35b-a3b-specialists`: `Qwen/Qwen4-35B-A3B`, seed 8401, 18 categories, 6 samples/category/seed (108 texts).
- Held-out external reference set: `/opt/holoio-bench/diversity_external.json`, snapshot of public lm-evaluation-harness docs on node: 125 items across `arc_challenge`, `gsm8k`, `piqa`, `truthfulqa_mc2`, `winogrande`; sha256 `26f9ed2e951047175d792c0d257b56da5ad530dee81120e79a498ee1ce1c538a` (repo copy `results/diversity_external_snapshot.json`).
- Metrics via `swarm/diversity.py` `measure_pool`: `n`, `external_n`, pairwise cosine stats, `effective_rank`/`effective_rank_norm`, `semantic_entropy`, `duplicate_rate`, `bigram_novelty`, `trigram_novelty`, external n-gram coverage.
- Stop-training gate via `should_train` with `DEFAULT_THRESHOLDS`; live response reports `should_train`, `should_train_reason`, `all_pools_diverse`, and `blocked_pools`.
- Training policy field: deterministic outside generator only; market traffic is not used and not assumed to fix collapse (`market_traffic_assumed: false`).

## Live state (current)

- `qwen4-35b-a3b-specialists`: gate passed (`effective_rank_norm=0.303 >= 0.287`, `semantic_entropy=0.876`, `duplicate_rate=0.102`, `bigram_novelty=0.951`).
- `qwen3.5-0.8b-specialists`: gate blocked honestly: `effective_rank_norm=0.184 < 0.60*external(0.478)=0.287`, while mean cosine 0.174, duplicate rate 0.144, semantic entropy 0.828, bigram novelty 0.962, trigram novelty 0.997 pass. `blocked_pools` lists this pool so training can stop or diversify the generator.

Monitoring response is cached 30s and signed with the registry hr1 key (`holo-gw`).

## Conformance

`scripts/conformance_ac2_diversity.py` -> `results/ac2_diversity_conformance.json` 6/6 true:
- endpoint HTTP 200 with valid Ed25519 receipt and body hash
- schema/live monitoring/cache TTL
- held-out external sets present (125 docs, 5 public suites, sha256 match)
- market traffic not assumed
- per-pool metrics + gate status present
- local recomputation from repo code + external snapshot matches live metrics/external_stats/gate exactly (`mismatches: []`)

## Files

- `scripts/holowire_registry.py`: `_diversity_payload()` and `GET /holoio/v1/diversity`.
- `scripts/conformance_ac2_diversity.py`, `results/ac2_diversity_conformance.json`, `results/diversity_external_snapshot.json`.
- Node files deployed on lt-1/chi-1: `/opt/holoio-bench/diversity_external.json`, `/opt/holoio-bench/swarm/diversity.py`, `/opt/holoio-bench/holoio/xmemory.py`; Caddy route `/holoio/v1/diversity` -> registry 17423.
