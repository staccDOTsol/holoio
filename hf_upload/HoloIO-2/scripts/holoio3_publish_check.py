#!/usr/bin/env python3
"""Validate HoloIO-3 rung publish requirements (SPEC v0.29) from two eval evidence files (apple_metal + amd_vulkan)."""
from __future__ import annotations
import argparse, json, pathlib, sys
ROOT=pathlib.Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from swarm.ladder import load_config, validate_fresh_seed, publish_ok, replay_verdict

def main():
    ap=argparse.ArgumentParser(); ap.add_argument("--config",default=str(ROOT/"configs"/"holoio3.json")); ap.add_argument("--metal-eval"); ap.add_argument("--amd-eval"); ap.add_argument("--out",default=str(ROOT/"results"/"holoio3_publish_check.json")); a=ap.parse_args()
    cfg=load_config(a.config); out={"rung":cfg["rung"],"status":"missing_eval_evidence","required_fresh_seed":cfg["fresh_eval_seed"]}
    if a.metal_eval and a.amd_eval and pathlib.Path(a.metal_eval).exists() and pathlib.Path(a.amd_eval).exists():
        me=json.loads(pathlib.Path(a.metal_eval).read_text()); ae=json.loads(pathlib.Path(a.amd_eval).read_text())
        try: validate_fresh_seed(me.get("heldout_seed"), cfg); fresh_ok=True
        except Exception as e: fresh_ok=False; out["seed_error"]=str(e)
        runs=[]
        for fam,ev,member in [("apple_metal",me,"mac"),("amd_vulkan",ae,"amd")]:
            for m in ev.get("heldout_exact",{}).get("sample_misses",[])[:0]: pass
            # per-case hashes should be supplied by eval evidence as case_outputs; fall back to aggregate digests
            for case,sha in ev.get("case_outputs_sha256",{}).items(): runs.append({"case":case,"family":fam,"member":member,"event":"ok","sha256":sha})
            if not ev.get("case_outputs_sha256"):
                runs.append({"case":"overall","family":fam,"member":member,"event":"ok","sha256":__import__("hashlib").sha256(json.dumps(ev.get("heldout_exact",{}),sort_keys=True).encode()).hexdigest()})
        rv=replay_verdict(runs)
        out.update({"fresh_seed_ok":fresh_ok,"metal_overall":me.get("heldout_exact",{}).get("overall"),"amd_overall":ae.get("heldout_exact",{}).get("overall"),"replay":rv})
        evidence={"fresh_seed":me.get("heldout_seed"),"overall":me.get("heldout_exact",{}).get("overall",0),"replay":rv,
                  "served_receipt_model_sha":False,"listed_new_manifest_slot":False,"pinned_solana_two_witnesses":False,"hf_pushed":False,"github_pushed":False}
        out["publish_check"]=publish_ok(evidence,cfg); out["status"]="evaluated_local_evidence_only" if rv["ok"] else "replay_failed"
    pathlib.Path(a.out).write_text(json.dumps(out,indent=2)); print(json.dumps(out,indent=2)); return 0
if __name__=="__main__": sys.exit(main())
