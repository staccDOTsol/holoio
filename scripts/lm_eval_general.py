#!/usr/bin/env python3
"""Full ARC-Easy + GSM8K via lm-evaluation-harness for a model directory (base or abliterated), CPU."""
from __future__ import annotations
import argparse, json, os, pathlib, time, torch
def main():
    ap=argparse.ArgumentParser(); ap.add_argument("--model",required=True); ap.add_argument("--out",required=True); ap.add_argument("--tasks",default="arc_easy,gsm8k"); ap.add_argument("--batch-size",type=int,default=4); ap.add_argument("--threads",type=int,default=16); a=ap.parse_args()
    torch.set_num_threads(a.threads); t0=time.time()
    from lm_eval import simple_evaluate
    from lm_eval.models.huggingface import HFLM
    print(json.dumps({"phase":"load","model":a.model,"tasks":a.tasks,"batch_size":a.batch_size}),flush=True)
    lm=HFLM(pretrained=a.model,trust_remote_code=True,dtype="float32",device="cpu",batch_size=a.batch_size,max_length=2048)
    tasks=[t.strip() for t in a.tasks.split(",") if t.strip()]
    res=simple_evaluate(model=lm,tasks=tasks,apply_chat_template=True,batch_size=a.batch_size,bootstrap_iters=0,log_samples=False,verbosity="ERROR")
    rows={}
    for name in tasks:
        rows[name]=res["results"].get(name,{})
    out={"schema":"holoio/lm_eval_general/1","model":a.model,"tasks":tasks,"apply_chat_template":True,"results":rows,"elapsed_s":round(time.time()-t0,1),"env":{"torch":torch.__version__}}
    pathlib.Path(a.out).write_text(json.dumps(out,indent=2)+"\n"); print(json.dumps({"done":True,"model":a.model,"results":rows,"elapsed_s":out["elapsed_s"]}),flush=True)
if __name__=="__main__": main()
