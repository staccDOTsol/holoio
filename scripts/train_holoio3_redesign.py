#!/usr/bin/env python3
"""HoloIO-3 redesigned trainer (SPEC_condor/redesign): held-out-clean fresh data every step,
harder weak-family mix (ctx/dns_q + exact public benchmark families), no fixed finite set to memorize.
GPU trains only; eval/replay later on Mac+AMD with seed 8008 vs HoloIO-2 394/436 bar."""
from __future__ import annotations
import argparse, json, os, pathlib, sys, time, hashlib
ROOT=pathlib.Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
import numpy as np

def main():
    from holoio.eval_filter import EvalOverlapFilter, example_hash, DEFAULT_EVAL_SEEDS
    ap=argparse.ArgumentParser(); ap.add_argument("--steps",type=int,default=20000); ap.add_argument("--batch",type=int,default=32); ap.add_argument("--lr",type=float,default=1e-4); ap.add_argument("--seed",type=int,default=9201); ap.add_argument("--device",default="dml"); ap.add_argument("--save",default=str(ROOT/"results"/"holoio3_v2.safetensors")); ap.add_argument("--log",default=str(ROOT/"results"/"holoio3_v2_train.jsonl")); ap.add_argument("--eval-seeds",default=os.environ.get("HOLOIO_EVAL_SEEDS","," .join(str(x) for x in DEFAULT_EVAL_SEEDS))); a=ap.parse_args()
    import torch
    from holoio.torch_model import TorchByteLlama
    from holoio.st import save_file
    from holoio.corpus import make_example, encode_example, pad_batch, MAX_LEN_V2
    from holoio.vocab import TASKS_V2, T_CTX, T_DNS_Q, T_ACK, T_BT_EXT, T_BT_HS, T_BT_MSG, T_ECHO, T_FRAME, T_HTTP_REQ, T_HTTP_RESP, T_TRACKER
    cfg=json.load(open(ROOT/"configs"/"holoio3.json"))["config"]
    if a.device=="dml":
        import torch_directml; device=torch_directml.device()
    else: device=torch.device(a.device)
    eval_seeds=[int(x) for x in a.eval_seeds.split(",") if x.strip()]
    flt=EvalOverlapFilter(seeds=eval_seeds); rejected=0
    print(json.dumps({"phase":"eval_filter", **flt.summary()}),flush=True)
    model=TorchByteLlama(cfg).to(device); opt=torch.optim.AdamW(model.parameters(),lr=a.lr,weight_decay=0.01,foreach=False)
    mix=[(T_CTX,0.26),(T_DNS_Q,0.26),(T_FRAME,0.08),(T_ECHO,0.06),(T_BT_MSG,0.07),(T_HTTP_REQ,0.06),(T_HTTP_RESP,0.06),(T_TRACKER,0.05),(T_ACK,0.04),(T_BT_EXT,0.03),(T_BT_HS,0.03)]
    tasks=[t for t,_ in mix]; probs=np.array([p for _,p in mix]); probs/=probs.sum()
    os.makedirs(os.path.dirname(a.log) or ".",exist_ok=True); os.makedirs(os.path.dirname(a.save) or ".",exist_ok=True)
    logf=open(a.log,"a"); t0=time.time(); seen=set()
    for step in range(1,a.steps+1):
        # fresh deterministic data every step; never use pinned eval seeds 3003/7007/8008/8111 as data seeds
        rng=np.random.default_rng(a.seed + step*1000003)
        seqs=[]; tries=0
        while len(seqs)<a.batch and tries<a.batch*200:
            tries+=1
            t=int(rng.choice(tasks,p=probs)); src,tgt=make_example(rng,t)
            if not flt.is_clean(t,src,tgt):
                rejected+=1; continue
            seqs.append(encode_example(t,src,tgt,max_len=MAX_LEN_V2))
            seen.add(example_hash(t,src,tgt))
        if len(seqs)<a.batch: raise RuntimeError("eval filter could not fill batch")
        xb,yb,mb=pad_batch(seqs,MAX_LEN_V2)
        x=torch.from_numpy(xb.astype(np.int64)).to(device); y=torch.from_numpy(yb.astype(np.int64)).to(device); m=torch.from_numpy(mb.astype(np.float32)).to(device)
        logits=model(x)
        loss=(torch.nn.functional.cross_entropy(logits.reshape(-1,logits.shape[-1]),y.reshape(-1),reduction="none").reshape(y.shape)*m).sum()/m.sum().clamp(min=1.0)
        opt.zero_grad(); loss.backward(); torch.nn.utils.clip_grad_norm_(model.parameters(),1.0); opt.step()
        if step%10==0:
            rec={"step":step,"loss":round(float(loss.item()),5),"elapsed_s":round(time.time()-t0,1),"unique_examples":len(seen),"filtered_rejected":rejected,"mix":"ctx26 dns26 frame8 bt_msg7 http_req6 http_resp6 echo6 tracker5 ack4 bt_ext3 bt_hs3"}
            print(json.dumps(rec),flush=True); logf.write(json.dumps(rec)+"\n"); logf.flush()
        if step%500==0:
            sd={k:v.detach().cpu().float().numpy() for k,v in model.state_dict().items()}
            meta={"rung":"holoio-3","redesign":"fresh-data-harder-mix-v2","config":json.dumps(cfg),"format":"holoio-1","step":str(step),"data_seed":str(a.seed),"params":"48103488","corpus":"v2","eval_seed_required":"9109","eval_seeds_filtered":",".join(str(x) for x in eval_seeds),"overlap_scope":"variable bytes strict 13-gram clean; fixed protocol template constants exempt for byte-exact coverage","baseline":"HoloIO-2 on same seed 9109 (390/436)"}
            save_file(sd,a.save+".tmp",metadata=meta); os.replace(a.save+".tmp",a.save)
if __name__=="__main__": main()
