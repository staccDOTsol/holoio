#!/usr/bin/env python3
"""HoloIO-3 (~48M / ~50M target) trainer for Cherry GPU build machine (trains ONLY; no eval/replay here).
Uses torch (CUDA/DirectML/CPU) and the same byte corpus v2 + TorchByteLlama architecture."""
from __future__ import annotations
import argparse, json, os, pathlib, sys, time
ROOT = pathlib.Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT))
from swarm.ladder import load_config, param_count

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT/"configs"/"holoio3.json"))
    ap.add_argument("--steps", type=int, default=100000)
    ap.add_argument("--batch", type=int, default=32)
    ap.add_argument("--lr", type=float, default=8e-5)
    ap.add_argument("--seed", type=int, default=1101)
    ap.add_argument("--device", default="cuda")
    ap.add_argument("--save", default=str(ROOT/"results"/"holoio3.safetensors"))
    ap.add_argument("--log", default=str(ROOT/"results"/"holoio3_train.jsonl"))
    ap.add_argument("--dry-run", action="store_true")
    a=ap.parse_args()
    cfgdoc=load_config(a.config); cfg=cfgdoc["config"]; n=param_count(cfg)
    if n != cfgdoc.get("expected_params"): print(f"WARN params {n} != expected {cfgdoc.get('expected_params')}", file=sys.stderr)
    plan={"rung":cfgdoc["rung"],"config":cfg,"params":n,"steps":a.steps,"batch":a.batch,"lr":a.lr,"seed":a.seed,
          "device":a.device,"save":a.save,"gpu_trains_only":True,"eval_replay_on_gpu":False,
          "note":"Cherry build server trains and copies checkpoint off; eval/replay run on Mac (apple_metal) and AMD (amd_vulkan)"}
    if a.dry_run:
        print(json.dumps(plan, indent=2)); return 0
    import torch
    from holoio.torch_model import TorchByteLlama
    from holoio.st import save_file
    from holoio.corpus import make_example, encode_example, pad_batch, MAX_LEN_V2
    from holoio.vocab import TASKS_V2
    if a.device == "dml":
        import torch_directml; device=torch_directml.device()
    else:
        device=torch.device(a.device)
    model=TorchByteLlama(cfg).to(device); opt=torch.optim.AdamW(model.parameters(), lr=a.lr, weight_decay=0.01)
    import numpy as np
    rng=np.random.default_rng(a.seed); tasks=list(TASKS_V2.values())
    os.makedirs(os.path.dirname(a.log) or ".", exist_ok=True); os.makedirs(os.path.dirname(a.save) or ".", exist_ok=True)
    logf=open(a.log,"a"); t0=time.time()
    for step in range(1,a.steps+1):
        seqs=[]
        for _ in range(a.batch):
            t=tasks[int(rng.integers(0,len(tasks)))]; src,tgt=make_example(rng,t); seqs.append(encode_example(t,src,tgt,max_len=MAX_LEN_V2))
        xb,yb,mb=pad_batch(seqs,MAX_LEN_V2)
        x=torch.from_numpy(xb.astype(np.int64)).to(device); y=torch.from_numpy(yb.astype(np.int64)).to(device); m=torch.from_numpy(mb.astype(np.float32)).to(device)
        logits=model(x)
        loss=(torch.nn.functional.cross_entropy(logits.reshape(-1,logits.shape[-1]),y.reshape(-1),reduction="none").reshape(y.shape)*m).sum()/m.sum().clamp(min=1.0)
        opt.zero_grad(); loss.backward(); torch.nn.utils.clip_grad_norm_(model.parameters(),1.0); opt.step()
        if step%10==0 or step==a.steps:
            rec={"step":step,"loss":round(float(loss.item()),5),"elapsed_s":round(time.time()-t0,1)}; print(json.dumps(rec),flush=True); logf.write(json.dumps(rec)+"\n"); logf.flush()
        if step%500==0 or step==a.steps:
            sd={k:v.detach().cpu().float().numpy() for k,v in model.state_dict().items()}
            meta={"rung":"holoio-3","config":json.dumps(cfg),"format":"holoio-1","step":str(step),"seed":str(a.seed),"params":str(n),"corpus":cfgdoc.get("corpus","v2")}
            save_file(sd,a.save+".tmp",metadata=meta); os.replace(a.save+".tmp",a.save)
    return 0
if __name__=="__main__": sys.exit(main())
