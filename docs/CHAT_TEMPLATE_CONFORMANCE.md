# Chat template conformance

Evidence: results/chat_template_conformance.json (12/12 checks true)
Script: scripts/chat_template_conformance.py

Served specialist repos (`staccs/Qwen3.5-0.8B-HoloIO-Specialists`, `staccs/Qwen4-35B-A3B-HoloIO-Specialists`) ship adapter safetensors only and contain no tokenizer_config.json, chat_template.jinja or chat_template.json override. Serving loads the base repo tokenizer and applies its shipped template via `AutoTokenizer.apply_chat_template`.

Pinned base revisions:
- Qwen/Qwen3.5-0.8B rev 2fc06364715b: template from tokenizer_config.json chat_template, sha256 273d8e0e683b8850...
- Qwen/Qwen4-35B-A3B rev c93e56b88723: tokenizer_config.json has chat_template null; template is tokenizer-compat/chat_template.jinja, sha256 33d8fe1cbc49b332...

For a system+user conversation with add_generation_prompt=True:
- official transformers 5.27.1 AutoTokenizer.apply_chat_template output is deterministic across two fresh loads
- an independent Jinja render of the fetched template matches the official output byte-exact on both bases (rendered sha256 b69ee22206680ff3... and 13114256d602d771...)
- token id sequences hashed (27 and 37 tokens)

Honest limit: Qwen4 uses a custom tokenizer with trust_remote_code; conformance pins the exact HF repo revision and template sha256.
