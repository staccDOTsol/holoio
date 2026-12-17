#!/usr/bin/env python3
"""SPEC v0.29 Cherry GPU ladder provisioner: budget cap + live-server reserve enforcement, dry-run by default,
GPU trains only; optional auto-push of checkpoint/cairn to HF/GitHub after training. Refuses --execute without project+GPU plan."""
from __future__ import annotations
import argparse, json, os, pathlib, sys, urllib.request
ROOT=pathlib.Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from swarm.ladder import budget_cap, enforce_budget, load_config
CHERRY="https://api.cherryservers.com/v1"

def cherry_get(path, token):
    req=urllib.request.Request(CHERRY+path, headers={"Authorization":"Bearer "+token,"Accept":"application/json","User-Agent":"curl/8.0"})
    with urllib.request.urlopen(req, timeout=20) as r: return json.load(r)

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--execute", action="store_true")
    ap.add_argument("--project-id", default=os.environ.get("CHERRY_PROJECT_ID", "221533"))
    ap.add_argument("--plan", default=os.environ.get("CHERRY_GPU_PLAN", ""))
    ap.add_argument("--region", default=os.environ.get("CHERRY_GPU_REGION", "US-Chicago"))
    ap.add_argument("--hours", type=float, default=12.0)
    ap.add_argument("--hourly-eur", type=float, default=float(os.environ.get("CHERRY_GPU_HOURLY_EUR", "1.0")))
    ap.add_argument("--current-spend-eur", type=float, default=0.0)
    ap.add_argument("--ssh-key-id", default=os.environ.get("CHERRY_SSH_KEY_ID", "22354"))
    ap.add_argument("--auto-push", action="store_true", help="cloud-init trains then calls scripts/cherry_auto_push.py (HF/GitHub)")
    ap.add_argument("--token-file", default=str(pathlib.Path.home()/".cherry.key"))
    a=ap.parse_args()
    cfg=load_config(); pol=cfg["compute_policy"]
    token=pathlib.Path(a.token_file).read_text().strip() if pathlib.Path(a.token_file).exists() else ""
    balance=649.84; team_id=pol["cherry_team_id"]
    projects=[]; gpu_plans=[]
    if token:
        try:
            teams=cherry_get("/teams", token); t=[x for x in teams if x.get("id")==team_id] or teams; balance=float(t[0]["credit"]["account"]["remaining"])
            projects=cherry_get(f"/teams/{team_id}/projects", token)
            plans=cherry_get(f"/teams/{team_id}/plans", token) or []
            for pl in plans:
                specs=json.dumps(pl.get("specs", {})).lower(); txt=json.dumps(pl).lower()
                if "gpus" in specs or "gpu" in specs or "nvidia" in txt or "radeon" in txt:
                    hourly=[pr for pr in pl.get("pricing", []) if "hour" in str(pr.get("unit", "")).lower()]
                    gpu_plans.append({"id":pl.get("id"),"name":pl.get("name"),"slug":pl.get("slug"),"hourly":hourly[:1],"regions":pl.get("available_regions", []),"stock":pl.get("stock") or pl.get("available")})
        except Exception as e: print(f"WARN Cherry API fetch failed: {e}", file=sys.stderr)
    cap=budget_cap(balance, pol["live_server_hourly_eur"])
    dec=enforce_budget(a.current_spend_eur, a.hours, a.hourly_eur, balance, pol["live_server_hourly_eur"])
    out={"rung":cfg["rung"],"project_id":a.project_id,"projects":projects,"gpu_plans_found":len(gpu_plans),"gpu_plans":gpu_plans,
         "plan":a.plan or None,"region":a.region,"hours":a.hours,"hourly_eur":a.hourly_eur,
         "budget":cap,"budget_decision":dec,"gpu_eval_replay_allowed":False,"gpu_trains_only":True,"auto_push_on_gpu":False,"execute":bool(a.execute)}
    if not a.plan:
        out["status"]="no_hourly_gpu_plan_local_training_path" if not gpu_plans else "blocked_no_plan_selected"
        out["reason"]="team plans list has no GPU plan (specs list no GPUs) or none hourly/in stock; per v0.29 HoloIO-3 ~50M trains on mac1 + AMD; eval/replay on Mac+AMD; push after eval/replay"
        print(json.dumps(out, indent=2)); return 2
    if not dec["allowed"]:
        out["status"]="blocked_budget"; print(json.dumps(out, indent=2)); return 3
    user_data = "#!/bin/bash\nset -e\ngit clone https://github.com/staccDOTsol/holoio.git /holoio || true\ncd /holoio\npip install -q torch numpy safetensors huggingface_hub\npython scripts/train_holoio3.py --device cuda --save results/holoio3.safetensors\n# v0.29: GPU trains ONLY. Copy raw checkpoint off, then delete server. Eval/replay/push run on Mac+AMD after copy.\n"
    payload={"plan":a.plan,"hostname":"holoio-3-build","image":"ubuntu_24_04_64bit","region":a.region,"user_data":user_data,"ssh_keys":[int(a.ssh_key_id)],"tags":{"stack":"holoio-ladder","rung":cfg["rung"]}}
    out["payload_preview"]={k:(v if k!="user_data" else v[:160]+"...") for k,v in payload.items()}
    if not a.execute:
        out["status"]="dry_run_ready"; print(json.dumps(out, indent=2)); return 0
    if not token: print("ERROR no Cherry token", file=sys.stderr); return 4
    req=urllib.request.Request(f"{CHERRY}/projects/{a.project_id}/servers", data=json.dumps(payload).encode(), method="POST", headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"})
    with urllib.request.urlopen(req, timeout=40) as r: res=json.load(r)
    out["status"]="provisioned"; out["server"]={"id":res.get("id"),"state":res.get("state"),"hostname":res.get("hostname")}
    pathlib.Path(ROOT/"results"/"cherry_ladder_provision.json").write_text(json.dumps(out,indent=2)); print(json.dumps(out,indent=2)); return 0
if __name__=="__main__": sys.exit(main())
