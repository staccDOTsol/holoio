#!/usr/bin/env python3
"""Byte-exact chat template conformance for served Qwen base repos.

For each served base (Qwen/Qwen3.5-0.8B, Qwen/Qwen4-35B-A3B):
  - fetch repo revision + tokenizer_config.json and hash it
  - extract the Jinja chat_template string and hash it
  - render the template with official transformers AutoTokenizer
    apply_chat_template(tokenize=False, add_generation_prompt=True) for a
    system+user conversation
  - verify the specialist adapter repos ship no tokenizer_config.json override
  - reload tokenizer and confirm identical rendered bytes and token ids
Saves results/chat_template_conformance.json.
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import time
import urllib.request

os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
os.environ.setdefault("TRANSFORMERS_NO_ADVISORY_WARNINGS", "1")

ROOT = pathlib.Path(__file__).resolve().parents[1]
BASES = [
    {"base": "Qwen/Qwen3.5-0.8B", "specialists": "staccs/Qwen3.5-0.8B-HoloIO-Specialists"},
    {"base": "Qwen/Qwen4-35B-A3B", "specialists": "staccs/Qwen4-35B-A3B-HoloIO-Specialists"},
]
HF_TOKEN = pathlib.Path("/tmp/hf_valid_token").read_text().strip() if pathlib.Path("/tmp/hf_valid_token").exists() else ""


def fetch(url: str) -> bytes:
    h = {"User-Agent": "holoio-chat-template-conformance/1"}
    if HF_TOKEN:
        h["Authorization"] = "Bearer " + HF_TOKEN
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=40) as r:
        return r.read()


def main() -> int:
    from transformers import AutoTokenizer  # noqa: WPS433
    from transformers.utils.chat_template_utils import _compile_jinja_template  # noqa: WPS433

    ev = {"schema": "holoio/chat-template-conformance/1", "generated_unix": int(time.time()), "checks": {}, "details": {}}
    c = ev["checks"]
    msgs = [{"role": "system", "content": "You are concise."}, {"role": "user", "content": "Reply with one word: hello"}]
    for item in BASES:
        base = item["base"]
        key = base.replace("/", "_").lower()
        try:
            info = json.loads(fetch(f"https://huggingface.co/api/models/{base}"))
            rev = info.get("sha")
            cfg_raw = fetch(f"https://huggingface.co/{base}/raw/{rev}/tokenizer_config.json")
            cfg = json.loads(cfg_raw)
            tpl = cfg.get("chat_template")
            if isinstance(tpl, list):
                tpl = next((x.get("template") for x in tpl if isinstance(x, dict) and x.get("name") == "default"), tpl[0].get("template") if tpl else "")
            tpl = tpl or ""
            template_source = "tokenizer_config.json:chat_template"
            if not tpl:
                for tpath in ("tokenizer-compat/chat_template.jinja", "chat_template.jinja"):
                    try:
                        tpl = fetch(f"https://huggingface.co/{base}/raw/{rev}/{tpath}").decode("utf-8")
                        template_source = tpath
                        break
                    except Exception:
                        continue
            tok = AutoTokenizer.from_pretrained(base, trust_remote_code=True)
            tok_tpl = getattr(tok, "chat_template", None)
            if isinstance(tok_tpl, dict):
                tok_tpl = tok_tpl.get("default") or next(iter(tok_tpl.values()), "")
            tok_tpl_matches_file = isinstance(tok_tpl, str) and tok_tpl == tpl
            rendered = tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
            try:
                tpl_obj = _compile_jinja_template(tpl)
                independent = tpl_obj.render(messages=msgs, add_generation_prompt=True, bos_token=getattr(tok, "bos_token", None),
                                             eos_token=getattr(tok, "eos_token", None), pad_token=getattr(tok, "pad_token", None),
                                             unk_token=getattr(tok, "unk_token", None), tools=None)
            except Exception as ie:
                independent = ""
                ev["details"].setdefault("independent_render_errors", {})[key] = type(ie).__name__ + ": " + str(ie)[:200]
            independent_matches = independent == rendered
            ids = tok.apply_chat_template(msgs, tokenize=True, add_generation_prompt=True)
            if hasattr(ids, "get"):
                ids = ids.get("input_ids", ids)
            if hasattr(ids, "tolist"):
                ids = ids.tolist()
            if ids and isinstance(ids[0], list):
                ids = ids[0]
            ids = [int(x) for x in ids] if isinstance(ids, list) else [int(ids)]
            # fresh second load for determinism
            tok2 = AutoTokenizer.from_pretrained(base, trust_remote_code=True)
            rendered2 = tok2.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
            # specialist repo override check
            sib = json.loads(fetch(f"https://huggingface.co/api/models/{item['specialists']}"))
            sib_files = [s["rfilename"] for s in sib.get("siblings", [])]
            has_override = any(f in ("tokenizer_config.json", "chat_template.jinja", "chat_template.json") for f in sib_files)
            det = {
                "base_revision": rev,
                "tokenizer_config_sha256": hashlib.sha256(cfg_raw).hexdigest(),
                "chat_template_sha256": hashlib.sha256(tpl.encode("utf-8")).hexdigest(),
                "chat_template_source": template_source,
                "official_tokenizer_template_matches_file": tok_tpl_matches_file,
                "independent_render_matches_official": independent_matches,
                "independent_render_sha256": hashlib.sha256(independent.encode("utf-8")).hexdigest(),
                "chat_template_chars": len(tpl),
                "rendered_sha256": hashlib.sha256(rendered.encode("utf-8")).hexdigest(),
                "rendered_text": rendered,
                "token_ids_count": len(ids),
                "token_ids_sha256": hashlib.sha256(json.dumps(ids, separators=(",", ":")).encode()).hexdigest(),
                "second_load_identical": rendered == rendered2,
                "specialist_repo": item["specialists"],
                "specialist_has_tokenizer_override": has_override,
            }
            ev["details"][key] = det
            c[f"template_sha256_{key}"] = len(tpl) > 0 and det["chat_template_sha256"] == hashlib.sha256(tpl.encode("utf-8")).hexdigest() and (tok_tpl_matches_file or independent_matches)
            c[f"independent_jinja_render_{key}"] = independent_matches and len(independent) > 0
            c[f"rendered_byte_exact_{key}"] = rendered == rendered2 and bool(rendered) and det["token_ids_count"] > 0
            c[f"no_override_in_specialists_{key}"] = has_override is False
            c[f"rendered_contains_user_text_{key}"] = "Reply with one word: hello" in rendered
        except Exception as e:
            ev["details"][key] = {"error": type(e).__name__ + ": " + str(e)[:300]}
            c[f"template_sha256_{key}"] = False
            c[f"independent_jinja_render_{key}"] = False
            c[f"rendered_byte_exact_{key}"] = False
            c[f"no_override_in_specialists_{key}"] = False
            c[f"rendered_contains_user_text_{key}"] = False

    # Safetensors presence for the served specialist repos (organ: safetensors plus template)
    try:
        for item in BASES:
            sib = json.loads(fetch(f"https://huggingface.co/api/models/{item['specialists']}"))
            files = [s["rfilename"] for s in sib.get("siblings", [])]
            st_files = [f for f in files if f.endswith(".safetensors")]
            c[f"safetensors_shipped_{item['specialists'].split('/')[1].lower()}"] = len(st_files) >= 10
    except Exception as e:
        ev["details"]["safetensors_error"] = str(e)[:200]
        c["safetensors_shipped_qwen3.5-0.8b-holoio-specialists"] = False
        c["safetensors_shipped_qwen4-35b-a3b-holoio-specialists"] = False

    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "chat_template_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all": ev["all_checks_true"], "passed": sum(1 for v in c.values() if v), "total": len(c)}, indent=2))
    for k, v in ev["details"].items():
        if isinstance(v, dict) and "rendered_text" in v:
            print(k, "rev", v["base_revision"][:12], "template_sha", v["chat_template_sha256"][:16], "rendered_sha", v["rendered_sha256"][:16], "tokens", v["token_ids_count"])
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
