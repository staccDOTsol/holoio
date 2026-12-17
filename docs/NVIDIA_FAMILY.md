# NVIDIA Nemotron 3.5 family and Decision-8B in HoloIO

## Decision model
`nvidia/NVIDIA-Nemotron-3.5-Decision-8B` (NVIDIA, released 2026-12-15, OpenMDW-1.1) is an 8.49B Ministral-3 dense bidirectional decision scorer, 128k input, one forward pass per question. It is not a chat-completion model. Inputs are `state` + `questions` (`choice`, `noul`, `score`); outputs are structured JSON choices/probabilities/scores.

Served locally on lt-1 and chi-1 via llama.cpp native System One API (llama.cpp commit `7b6f97fc...`, PR #33620) with GGUF Q5_K_M v2 (`6062a3d1...`, 5.7GB):
- `POST https://rpc.holosol.xyz/holoio/v1/decision` (System One request/response + `X-Holo-Receipt`)
- `POST https://rpc.holosol.xyz/holoio/v1/decision/route` (`state` + 2..64 `candidates` -> choice + probabilities)
- `GET /holoio/v1/decision/health`, `GET /holoio/v1/decision/specialists`
- Decision lanes listed in registry as `nemotron-3.5-decision-8b/<role>` for decision-router, model-router, tool-selector, escalation-gate, policy-check, triage, structured-output

## Family router models (dynamic discovery)
`scripts/holowire_nvidia.py` discovers live models from `https://router.huggingface.co/v1/models` (no hardcoded serving list) and routes through HF router with reasoning disabled by default. Live models: Nano-30B-A3B, Super-120B-A12B-FP8, Ultra-550B-A55B, 3.5-Lightning-30B-A3B, 3.5-Super-VL-120B-A12B.

## Dynamic lane matrix
Every discovered NVIDIA chat model gets all 18 hfindex categories (`reasoning-decision`, `coding`, `structured-output`, `science-medical`, `security`, `language`, `crypto`, `finance`, `agent-harness`, `knowledge-citation`, `alignment-research`, `creative-style`, `legal`, `multimodal`, `retrieval-embedding`, `language-fix`, `dialogue-care`, `marketing-seo`) plus model-specific `document-parse`. That is 91 callable router lane entries + 7 Decision lanes = 98 NVIDIA specialist entries; total live registry 122 models / 113 specialists. Lane ids are `<family-slug>/<category>` (for example `nemotron-3.5-lightning-30b-a3b/coding`). Lanes are dynamic prompt-routed capability lanes, not fine-tuned LoRA weights; calls carry hr1 receipts and resolved lane model ids.

Evidence: `results/nvidia_decision_conformance.json` 11/11 true (models list, dynamic lane matrix, decision health/specialists/choice+noul+score/route/receipt, missing auth 401, family chat receipt, lane chat served).
