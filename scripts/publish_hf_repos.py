#!/usr/bin/env python3
"""Upload HoloIO cards + artifacts to Hugging Face (models, dataset card, collection, bookends).

Run from repo root with the project venv (huggingface_hub installed):
    .venv/bin/python scripts/publish_hf_repos.py [--skip-holoio4] [--skip-q35] [--skip-bookends]
Token is read from HF_TOKEN or /tmp/hf_valid_token (never committed).
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import tempfile
import time
import zipfile

from huggingface_hub import HfApi, hf_hub_download

ROOT = pathlib.Path(__file__).resolve().parents[1]
CARDS = ROOT / "hf_cards"
COLLECTION = "staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e"
NEW_MODELS = [
    ("staccs/HoloIO-3", "HoloIO-3 ladder rung, 48.1M byte-native I/O, 432/436 seed 9109"),
    ("staccs/HoloIO-4", "HoloIO-4 ladder rung, 143.8M byte-native I/O, 428/436 seed 9109"),
    ("staccs/Qwen4-35B-A3B-HoloIO-Specialists", "Qwen4-35B-A3B 15 category PEFT LoRA specialists"),
    ("staccs/Qwen3.5-0.8B-HoloIO-Specialists", "Qwen3.5-0.8B 15 category LoRA specialists (v2)"),
]
BOOKEND = (
    "[HoloIO-3](https://huggingface.co/staccs/HoloIO-3) · "
    "[HoloIO-4](https://huggingface.co/staccs/HoloIO-4) · "
    "[Qwen4 Specialists](https://huggingface.co/staccs/Qwen4-35B-A3B-HoloIO-Specialists) · "
    "[Qwen3.5 Specialists](https://huggingface.co/staccs/Qwen3.5-0.8B-HoloIO-Specialists)"
)
LINKS_EXTRA = (
    " · [HoloIO-3](https://huggingface.co/staccs/HoloIO-3)"
    " · [HoloIO-4](https://huggingface.co/staccs/HoloIO-4)"
    " · [Qwen4 Specialists](https://huggingface.co/staccs/Qwen4-35B-A3B-HoloIO-Specialists)"
    " · [Qwen3.5 Specialists](https://huggingface.co/staccs/Qwen3.5-0.8B-HoloIO-Specialists)"
)


def token() -> str:
    t = os.environ.get("HF_TOKEN", "").strip()
    if not t:
        p = pathlib.Path("/tmp/hf_valid_token")
        t = p.read_text().strip() if p.exists() else ""
    if not t:
        raise SystemExit("no HF token (set HF_TOKEN or /tmp/hf_valid_token)")
    return t


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def ensure_repo(api: HfApi, repo_id: str, repo_type: str = "model", private: bool = False) -> None:
    api.create_repo(repo_id=repo_id, repo_type=repo_type, private=private, exist_ok=True)
    log(f"repo ready: {repo_id} ({repo_type})")


def up(api: HfApi, repo_id: str, path_or_fileobj, path_in_repo: str, repo_type: str = "model", msg: str | None = None):
    r = api.upload_file(
        path_or_fileobj=str(path_or_fileobj),
        path_in_repo=path_in_repo,
        repo_id=repo_id,
        repo_type=repo_type,
        commit_message=msg or f"add {path_in_repo}",
    )
    log(f"uploaded {repo_id}:{path_in_repo} -> {getattr(r, 'oid', '')[:12]}")
    return r


def upload_holoio3(api: HfApi) -> None:
    repo = "staccs/HoloIO-3"
    ensure_repo(api, repo)
    up(api, repo, CARDS / "HoloIO-3/README.md", "README.md", msg="card: HoloIO-3 48.1M rung, 432/436 seed 9109 self-run")
    up(api, repo, CARDS / "HoloIO-3/config.json", "config.json", msg="config: HoloIO-3 architecture + checkpoint sha")
    up(api, repo, ROOT / "results/eval_holoio3_v4_seed9109.json", "evidence/eval_holoio3_v4_seed9109.json", msg="evidence: HoloIO-3 v4 seed 9109 self-run eval")
    ckpt = ROOT / "results/holoio3_v4_final.safetensors"
    up(api, repo, ckpt, "model.safetensors", msg="weights: HoloIO-3 v4 final step 20000 (sha 7bdf916f)")
    log("HoloIO-3 done")


def upload_holoio4(api: HfApi, ckpt_path: pathlib.Path) -> None:
    repo = "staccs/HoloIO-4"
    ensure_repo(api, repo)
    up(api, repo, CARDS / "HoloIO-4/README.md", "README.md", msg="card: HoloIO-4 143.8M rung, 428/436 seed 9109 self-run (below HoloIO-3)")
    up(api, repo, CARDS / "HoloIO-4/config.json", "config.json", msg="config: HoloIO-4 architecture + checkpoint sha")
    up(api, repo, ROOT / "results/eval_holoio4_seed9109.json", "evidence/eval_holoio4_seed9109.json", msg="evidence: HoloIO-4 seed 9109 self-run eval")
    if not ckpt_path.exists():
        raise SystemExit(f"missing HoloIO-4 checkpoint: {ckpt_path}")
    up(api, repo, ckpt_path, "model.safetensors", msg="weights: HoloIO-4 final step 20000 (sha abe0c2e2)")
    log("HoloIO-4 done")


def upload_qwen4_meta(api: HfApi) -> None:
    repo = "staccs/Qwen4-35B-A3B-HoloIO-Specialists"
    ensure_repo(api, repo)
    up(api, repo, CARDS / repo.split("/")[-1] / "README.md", "README.md", msg="card: Qwen4-35B-A3B HoloIO specialists, 15/15 improved self-run")
    up(api, repo, CARDS / repo.split("/")[-1] / "summary.json", "summary.json", msg="summary: 15 Qwen4 specialist categories")
    up(api, repo, CARDS / repo.split("/")[-1] / "evidence/qwen4_specialists_summary.json", "evidence/qwen4_specialists_summary.json", msg="evidence: Qwen4 specialist eval summary")
    up(api, repo, CARDS / repo.split("/")[-1] / "evidence/arrow_live_eval.json", "evidence/arrow_live_eval.json", msg="evidence: Arrow live router eval 56/60")
    up(api, repo, ROOT / "scripts/train_qwen4_specialists.py", "scripts/train_qwen4_specialists.py", msg="code: Qwen4 specialist trainer")
    up(api, repo, ROOT / "scripts/serve_qwen4_specialists.py", "scripts/serve_qwen4_specialists.py", msg="code: Qwen4 multi-adapter server")
    up(api, repo, ROOT / "docs/QWEN4_FLEET.md", "docs/QWEN4_FLEET.md", msg="docs: Qwen4 fleet pipeline")
    log("Qwen4 metadata done (adapters uploaded from pod separately)")


def upload_qwen35(api: HfApi) -> None:
    repo = "staccs/Qwen3.5-0.8B-HoloIO-Specialists"
    ensure_repo(api, repo)
    folder = pathlib.Path("/tmp/q35_v2x/specialists/qwen3.5-0.8b")
    if not folder.exists():
        z = ROOT / "results/specialist_qwen3.5-0.8b_adapters_v2.zip"
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="q35_v2x_"))
        with zipfile.ZipFile(z) as zf:
            zf.extractall(tmp)
        folder = tmp / "specialists/qwen3.5-0.8b"
        log(f"extracted qwen3.5 adapters to {tmp}")
    r = api.upload_folder(
        folder_path=str(folder),
        repo_id=repo,
        repo_type="model",
        commit_message="adapters: 15 Qwen3.5-0.8B category LoRA adapters (v2, custom HoloIO format)",
    )
    log(f"uploaded qwen3.5 adapter folder -> {getattr(r, 'oid', '')[:12]}")
    up(api, repo, CARDS / repo.split("/")[-1] / "README.md", "README.md", msg="card: Qwen3.5-0.8B HoloIO specialists v2, 14/15 improved self-run")
    up(api, repo, CARDS / repo.split("/")[-1] / "evidence/specialist_speedrun_v2.json", "evidence/specialist_speedrun_v2.json", msg="evidence: Qwen3.5 specialist v2 speedrun")
    up(api, repo, ROOT / "scripts/train_hfindex_specialists.py", "scripts/train_hfindex_specialists.py", msg="code: specialist trainer")
    up(api, repo, ROOT / "scripts/serve_holoio_ladder.py", "scripts/serve_holoio_ladder.py", msg="code: serve-b Arrow/specialist server")
    log("Qwen3.5 done")


def upload_cairn_dataset(api: HfApi) -> None:
    repo = "staccs/holoio-cairns"
    ensure_repo(api, repo, repo_type="dataset")
    up(api, repo, CARDS / "holoio-cairns/README.md", "README.md", repo_type="dataset", msg="card: live cairn protocol API + vendored cairn engine endpoints")
    log("holoio-cairns README done")


def add_collection(api: HfApi) -> None:
    for repo_id, note in NEW_MODELS:
        try:
            api.add_collection_item(COLLECTION, repo_id, "model", note=note, exists_ok=True)
            log(f"collection += {repo_id}")
        except Exception as e:
            log(f"collection add failed for {repo_id}: {type(e).__name__}: {e}")


def update_bookends(api: HfApi) -> None:
    for repo in ("staccs/HoloIO-1", "staccs/HoloIO-2"):
        path = hf_hub_download(repo_id=repo, filename="README.md", repo_type="model", token=api.token)
        text = pathlib.Path(path).read_text()
        if "[HoloIO-3](https://huggingface.co/staccs/HoloIO-3)" in text:
            log(f"bookend already updated for {repo}")
            continue
        old = "[HoloIO-2](https://huggingface.co/staccs/HoloIO-2) · **Collection:**"
        new = "[HoloIO-2](https://huggingface.co/staccs/HoloIO-2) · " + BOOKEND + " · **Collection:**"
        if old not in text:
            log(f"bookend top pattern missing in {repo}, skipping top")
        else:
            text = text.replace(old, new, 1)
        old_link = "[HoloIO-2](https://huggingface.co/staccs/HoloIO-2) · [endpoint brief]"
        if old_link in text:
            text = text.replace(old_link, "[HoloIO-2](https://huggingface.co/staccs/HoloIO-2)" + LINKS_EXTRA + " · [endpoint brief]", 1)
        r = api.upload_file(
            path_or_fileobj=text.encode(),
            path_in_repo="README.md",
            repo_id=repo,
            repo_type="model",
            commit_message="bookend: link HoloIO-3/4, Qwen4 + Qwen3.5 specialist cards",
        )
        log(f"bookend updated {repo} -> {getattr(r, 'oid', '')[:12]}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--holoio4-ckpt", default="/tmp/release_ev/holoio4.safetensors")
    ap.add_argument("--skip-holoio3", action="store_true")
    ap.add_argument("--skip-holoio4", action="store_true")
    ap.add_argument("--skip-qwen4-meta", action="store_true")
    ap.add_argument("--skip-q35", action="store_true")
    ap.add_argument("--skip-cairn", action="store_true")
    ap.add_argument("--skip-collection", action="store_true")
    ap.add_argument("--skip-bookends", action="store_true")
    a = ap.parse_args()
    api = HfApi(token=token())
    if not a.skip_holoio3:
        upload_holoio3(api)
    if not a.skip_holoio4:
        upload_holoio4(api, pathlib.Path(a.holoio4_ckpt))
    if not a.skip_qwen4_meta:
        upload_qwen4_meta(api)
    if not a.skip_q35:
        upload_qwen35(api)
    if not a.skip_cairn:
        upload_cairn_dataset(api)
    if not a.skip_collection:
        add_collection(api)
    if not a.skip_bookends:
        update_bookends(api)
    print(json.dumps({"ok": True}))


if __name__ == "__main__":
    main()
