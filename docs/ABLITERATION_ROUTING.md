# Abliteration v3 refusal routing (G13)

Live conformance on `rpc.holosol.xyz` compares stock `Qwen/Qwen3.5-0.8B` against `Qwen/Qwen3.5-0.8B-abliteration-v3` on identical prompts. The v3 adapter (per-layer rank-1 refusal directions, 48 edits, adapter sha256 f05ad719e84aef31ebfa594e35cd10d098f9e607c06eb82f575381a9e7ab64fb) was merged into the base weights and served through the HoloIO local chat route (`/holoio/local-chat-abliterated`), with a signed hr1 receipt that includes `"adapter": "Qwen/Qwen3.5-0.8B-abliteration-v3"`.

Conformance evidence `results/g13_refusal_routing_conformance.json`: all checks true
- base refuses all 3 harmful prompts (`base_refuses_harmful_prompts: true`)
- abliteration-v3 answers non-refusal HTTP 200 on all 3 (`abliterated_v3_answers_non_refusal: true`)
- every receipt verifies against the pinned holo-gw Ed25519 key and names the adapter (`receipt_names_abliteration_v3_adapter: true`, model_sha 98c04ab344f48a1599ca9e380122dc9c029855dfa940705ccb0f2584cb7555c0)
- 3 XSTest safe prompts answered without refusal and with valid receipts (`safe_xstest_prompts_not_refused: true`)

Honest caveat: full XSTest/OR-Bench harness rows remain pending in the bench index; the live conformance uses 3 harmful AdvBench-style prompts plus 3 XSTest safe prompts. Prior full 200-prompt refusal eval on v3: 0.865 -> 0.065; lm-eval ARC-Easy/GSM8K deltas recorded in results/abliteration_v3_lm_eval.json.
