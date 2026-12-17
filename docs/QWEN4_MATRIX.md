# Qwen4-35B-A3B 15-specialist matrix (live)

Serving node: RunPod pod `xcsnm6iagj9323` (NVIDIA RTX PRO 6000 Blackwell Server Edition MIG 2g.48gb, 48GB-class VRAM, 125GB cgroup RAM), public proxy `https://xcsnm6iagj9323-19123.proxy.runpod.net`.

Loader: Unsloth `FastLanguageModel.from_pretrained('/workspace/base', load_in_4bit=True, max_seq_length=2048, offload_layers='auto')` over the prequantized `unsloth/Qwen4-35B-A3B-unsloth-bnb-4bit` checkpoint (routed experts NF4, n-gram table FP8, rest BF16), plus all 15 PEFT LoRA adapters from `staccs/Qwen4-35B-A3B-HoloIO-Specialists` loaded via `PeftModel.from_pretrained` / `load_adapter`.

Why Unsloth: plain `transformers` BitsAndBytes loading failed on the 47.375 GiB MIG GPU (`Bnb4BitHfQuantizer.validate_environment`, CPU/disk dispatch errors, caching allocator OOM/NVML assert while loading FP8 n-gram shards). Unsloth patches Qwen4 MoE and loads the 4-bit checkpoint in ~50s, fitting the GPU.

Server: `serve_qwen4_specialists.py --host 0.0.0.0 --port 19123 --base /workspace/base --base-id Qwen/Qwen4-35B-A3B --adapters /workspace/qwen4-adapters --unsloth` with system prompt tokenizer unwrapped from the Qwen4 processor (`raw_tok.tokenizer`).

Registry wiring: `https://xcsnm6iagj9323-19123.proxy.runpod.net` added to `/etc/holowire/sources.json` on both nodes; `/v1/models` now reports **137 models** including all 15 `qwen4-35b-a3b/<category>` specialists.

Categories: agent-harness, alignment-research, coding, creative-style, crypto, finance, knowledge-citation, language, legal, multimodal, reasoning-decision, retrieval-embedding, science-medical, security, structured-output.

Evidence: `results/qwen4_matrix_conformance.json` (registry lists 15, all 15 specialists answer live with adapter sha metadata).

Conformance: `results/qwen4_matrix_conformance.json` all_checks_true (registry lists all 15 qwen4-35b-a3b/<category>, all 15 specialists answer live, all 15 report adapter sha256 metadata). Sample outputs: coding `def add(a, b):`, structured-output `{"ok":true}`, reasoning-decision `17`, finance/adapter categories `ready`.

Registry counts after Qwen4 fleet live: 137 models total, all 15 Qwen4 specialists probed live; `/v1/models` probes all true (ladder, local-chat, Qwen4 proxy, local holoio, HF NVIDIA router, Decision-8B).
