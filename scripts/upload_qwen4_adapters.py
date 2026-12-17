#!/usr/bin/env python3
"""Run on the Qwen4 pod: upload the 15 specialist adapter dirs + summary.json to HF.

Reads token from /tmp/hf_tok (never committed). Skips PEFT's placeholder README.md files.
"""
from __future__ import annotations

import pathlib
import time

from huggingface_hub import HfApi

REPO = "staccs/Qwen4-35B-A3B-HoloIO-Specialists"
ROOT = pathlib.Path("/workspace/specialists/qwen4-35b-a3b")


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def main() -> None:
    tok = pathlib.Path("/tmp/hf_tok").read_text().strip()
    api = HfApi(token=tok)
    api.create_repo(repo_id=REPO, repo_type="model", exist_ok=True)
    log(f"repo ready: {REPO}")
    cats = sorted(d.name for d in ROOT.iterdir() if d.is_dir() and (d / "adapter_config.json").exists())
    log(f"uploading {len(cats)} category dirs from {ROOT}")
    r = api.upload_folder(
        folder_path=str(ROOT),
        repo_id=REPO,
        repo_type="model",
        ignore_patterns=["**/README.md", "README.md"],
        commit_message="adapters: 15 Qwen4-35B-A3B category PEFT LoRA specialists (15/15 improved self-run)",
    )
    log(f"upload_folder done oid={getattr(r, 'oid', '')} cats={len(cats)}")
    log("DONE")


if __name__ == "__main__":
    main()
