#!/usr/bin/env python3
"""Auto-push a HoloIO ladder checkpoint + training evidence from the build server to HF/GitHub staging (no eval/replay claims)."""
from __future__ import annotations
import argparse, json, os, pathlib, subprocess, sys
def plan_push(checkpoint, evidence, hf_repo="staccs/HoloIO-3-staging", gh_branch="ladder/holoio-3"):
    return {"checkpoint":checkpoint,"evidence":evidence,"hf_repo":hf_repo,"github_branch":gh_branch,
            "requires_env":["HF_TOKEN","GH_TOKEN"],"note":"stages training checkpoint + train log only; eval/replay/publish gates run on Mac+AMD"}
def main():
    ap=argparse.ArgumentParser(); ap.add_argument("--checkpoint",required=True); ap.add_argument("--evidence",required=True); ap.add_argument("--hf-repo",default="staccs/HoloIO-3-staging"); ap.add_argument("--gh-branch",default="ladder/holoio-3"); ap.add_argument("--dry-run",action="store_true")
    a=ap.parse_args(); plan=plan_push(a.checkpoint,a.evidence,a.hf_repo,a.gh_branch)
    if a.dry_run:
        print(json.dumps(plan,indent=2)); return 0
    from huggingface_hub import HfApi
    api=HfApi(token=os.environ.get("HF_TOKEN")); api.create_repo(repo_id=a.hf_repo, repo_type="model", exist_ok=True)
    api.upload_file(path_or_fileobj=a.checkpoint, path_in_repo="model.safetensors", repo_id=a.hf_repo, repo_type="model", commit_message="holoio-3 staging checkpoint from Cherry build server")
    if os.path.exists(a.evidence): api.upload_file(path_or_fileobj=a.evidence, path_in_repo="evidence/train.jsonl", repo_id=a.hf_repo, repo_type="model", commit_message="holoio-3 train log")
    print(json.dumps({"pushed":True,"hf_repo":a.hf_repo,"checkpoint":a.checkpoint}))
    return 0
if __name__=="__main__": sys.exit(main())
