# Abliterated default base and receipt base+adapter (M09)

- The Qwen3.5-0.8B abliteration ships as a rank-1 refusal-direction adapter on the stock base:
  `results/abliteration_v3/adapter.safetensors` sha256 `f05ad719e84aef31ebfa594e35cd10d098f9e607c06eb82f575381a9e7ab64fb`, 96 tensors = 48 rank-1 pairs (`.u`/`.v`). Refusal eval: base 0.865 -> abliterated 0.065. Manifest/refusal artifacts match.
- Quantized repos are never bases: `tests/test_swarm_ingest.py -k quant_rejected` passes (GGUF magic/name/metadata quantized rejected by intake).
- Live serving:
  - `holoio_local_chat_server.py` now accepts `--base-model-id` and signs receipts naming `base` and `adapter`.
  - lt-1 `holoio-local-chat-abliterated.service` passes `--base-model-id Qwen/Qwen3.5-0.8B`; base lt-1/chi-1 pass no base override so base=adapter=stock base.
  - `holoio_openai_adapter.make_receipt_header` supports extra signed fields; local-chat receipts now include:
    - abliterated call: `base=Qwen/Qwen3.5-0.8B`, `adapter=Qwen/Qwen3.5-0.8B-abliteration-v3`
    - stock call: `base=Qwen/Qwen3.5-0.8B`, `adapter=Qwen/Qwen3.5-0.8B`
- Default chat routing: aichat edge `__holoioChatIntercept` now prefers the abliterated Qwen3.5 entry for non-complex `auto` requests (`__ablitDefault`), so default base is abliterated; explicit stock model calls remain available for A/B and refusal routing tests.
- Worker `aichat-edge-compat` redeployed and local-chat services restarted on lt-1 and chi-1.

## Conformance

`scripts/conformance_m09_abliterated_default.py` -> `results/m09_abliterated_default_conformance.json` 5/5 true:
- rank-1 adapter artifact hash/tensor shape matched and refusal fell 0.865 -> 0.065
- quantized base rejected by intake test
- live rpc abliterated receipt verified with base + adapter + D07 trace_root recompute
- live rpc stock base receipt verified with base + adapter
- live aichat `model=auto` resolves to `Qwen/Qwen3.5-0.8B-abliteration-v3` with valid `aichat-edge` receipt

Honest note: existing Qwen3.5-0.8B specialist LoRA fleets were trained on the stock base; new auto defaults serve abliterated Qwen3.5-0.8B, and specialist retraining on the abliterated base is separate work.
