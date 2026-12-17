#!/usr/bin/env python3
"""Faster torch CPU exact eval: batch all items per task (right-padded) instead of grouping by exact prompt length."""
from __future__ import annotations
import argparse, json, os, sys, time, torch
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0,ROOT)
from holoio.torch_model import TorchByteLlama
from holoio.st import load_file, load_metadata
from holoio.vocab import CORPORA, TASK_NAMES, EOS
from holoio.corpus import fixed_eval_set, prompt_for

def eval_exact(model, device, seed=8601, per_task=40, tasks=None, batch=40):
    items=fixed_eval_set(seed,per_task=per_task,tasks=tasks); bytask={}
    for t,src,tgt in items: bytask.setdefault(t,[]).append((src,tgt))
    stats={}; misses=[]
    for task,its in bytask.items():
        name=TASK_NAMES[task]
        for k in range(0,len(its),batch):
            sub=its[k:k+batch]; prompts=[prompt_for(task,src) for src,_ in sub]; B=len(prompts)
            L0=max(len(p) for p in prompts); max_new=max(2,max(76, max(len(t) for _,t in sub)+2))
            cur=torch.zeros((B,L0+max_new),dtype=torch.long,device=device)
            for i,p in enumerate(prompts): cur[i,:len(p)]=torch.tensor(p,dtype=torch.long)
            lens=[len(p) for p in prompts]; outs=[bytearray() for _ in sub]; done=[False]*B
            with torch.inference_mode():
                for step in range(max_new):
                    L=max(lens)
                    logits=model(cur[:,:L])
                    idx=torch.tensor([l-1 for l in lens],device=device)
                    nxt=logits[torch.arange(B,device=device),idx,:].argmax(-1).cpu().tolist()
                    for i,t in enumerate(nxt):
                        if done[i]: continue
                        if int(t)==EOS: done[i]=True
                        else: outs[i].append(int(t)); cur[i,lens[i]]=int(t); lens[i]+=1
                    if all(done): break
            for (src,tgt),got in zip(sub,outs):
                s=stats.setdefault(name,{"ok":0,"n":0}); s["n"]+=1
                if bytes(got)==tgt: s["ok"]+=1
                elif len(misses)<20: misses.append({"task":name,"want":tgt.hex(),"got":bytes(got).hex()})
        print(json.dumps({"task":name,"ok":stats[name]["ok"],"n":stats[name]["n"]}),flush=True)
    ok=sum(s["ok"] for s in stats.values()); n=sum(s["n"] for s in stats.values())
    return {"overall":round(ok/max(1,n),4),"ok":ok,"n":n,"per_task":{k:{"ok":v["ok"],"n":v["n"],"acc":round(v["ok"]/max(1,v["n"]),4)} for k,v in sorted(stats.items())},"sample_misses":misses}

def main():
    ap=argparse.ArgumentParser(); ap.add_argument("--checkpoint",required=True); ap.add_argument("--corpus",default="v2"); ap.add_argument("--seed",type=int,default=8601); ap.add_argument("--per-task",type=int,default=40); ap.add_argument("--device",default="cpu"); ap.add_argument("--out",required=True); a=ap.parse_args(); t0=time.time()
    torch.set_num_threads(os.cpu_count() or 8); device=torch.device(a.device)
    tensors=load_file(a.checkpoint); meta=load_metadata(a.checkpoint); cfg=json.loads(meta["config"])
    model=TorchByteLlama(cfg).to(device); model.load_holoio_tensors(tensors); model.eval()
    res={"checkpoint":a.checkpoint,"backend":"torch-"+a.device,"meta":dict(meta),"corpus":a.corpus}; res["heldout_exact"]=eval_exact(model,device,a.seed,a.per_task,list(CORPORA[a.corpus].values())); res["heldout_seed"]=a.seed; res["elapsed_s"]=round(time.time()-t0,1)
    os.makedirs(os.path.dirname(a.out) or ".",exist_ok=True); json.dump(res,open(a.out,"w"),indent=2); print(json.dumps({"seed":a.seed,"overall":res["heldout_exact"]["overall"],"ok":res["heldout_exact"]["ok"],"n":res["heldout_exact"]["n"],"elapsed_s":res["elapsed_s"]}),flush=True)
if __name__=="__main__": main()
