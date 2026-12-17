#!/usr/bin/env python3
"""SPEC v0.31 score base on public exact benchmark -> pick weakest by score -> post signed claim -> manual LoRA train.
Uses transformers only (no peft): manual LoRA on q_proj/v_proj; Qwen/Qwen2.5-0.5B (fits AMD box)."""
from __future__ import annotations
import hashlib, json, os, pathlib, sys, time, urllib.request, urllib.error
ROOT=pathlib.Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from swarm.holo_cairn import canonical, cairn_hash
from swarm.specialist_claims import make_specialist_claim, verify_specialist_claim, is_duplicate, claim_triple
from scripts.select_specialist_family import load_benchmark, score_families, pick_weakest
BASE="C:/Users/User/holoio/models/qwen25-05b"; SEED=8101; MACHINE="amd-win1"; TRANSPORT="https://rpc.holosol.xyz/cairn/v1"; OUT=ROOT/"results"/"specialist_claims.json"

def post_json(url, raw):
    req=urllib.request.Request(url,data=raw,method="POST",headers={"Content-Type":"application/json","User-Agent":"holoio-specialist/1"})
    try:
        with urllib.request.urlopen(req,timeout=15) as r: return r.status,json.loads(r.read())
    except urllib.error.HTTPError as e:
        try: return e.code,json.loads(e.read())
        except Exception: return e.code,{}

def main():
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    torch.manual_seed(SEED); torch.set_num_threads(6); t0=time.time()
    rows=load_benchmark(ROOT/"benchmarks"/"public_exact_v1.jsonl")
    print(json.dumps({"phase":"load_base","base":BASE,"local_model":"qwen25-05b"}),flush=True)
    tok=AutoTokenizer.from_pretrained(BASE)
    if tok.pad_token is None: tok.pad_token=tok.eos_token
    model=AutoModelForCausalLM.from_pretrained(BASE,torch_dtype=torch.float32); model.eval()
    def gen(prompt):
        msgs=[{"role":"user","content":prompt}]
        text=tok.apply_chat_template(msgs,tokenize=False,add_generation_prompt=True) if getattr(tok,"chat_template",None) else prompt
        inp=tok(text,return_tensors="pt",truncation=True,max_length=256)
        with torch.inference_mode(): out=model.generate(**inp,max_new_tokens=16,do_sample=False,pad_token_id=tok.pad_token_id)
        return tok.decode(out[0][inp["input_ids"].shape[1]:],skip_special_tokens=True)
    scores=score_families(rows,gen); family=pick_weakest(scores)
    print(json.dumps({"phase":"scored","scores":scores,"picked_family":family,"elapsed_s":round(time.time()-t0,1)}),flush=True)
    # signed claim + duplicate check
    slot=json.loads(urllib.request.urlopen(urllib.request.Request("https://solana-rpc.publicnode.com",data=json.dumps({"jsonrpc":"2.0","id":1,"method":"getSlot","params":[{"commitment":"finalized"}]}).encode(),headers={"Content-Type":"application/json"}),timeout=15).read())["result"]
    key=Ed25519PrivateKey.from_private_bytes(hashlib.sha256(b"holoio-amd-specialist-key-v1").digest())
    existing=json.loads(urllib.request.urlopen(urllib.request.Request(TRANSPORT,headers={"User-Agent":"holoio-specialist/1"}),timeout=15).read()).get("cairns",[])
    dup=is_duplicate(existing,BASE,family,SEED)
    claim=make_specialist_claim(BASE,family,SEED,MACHINE,key,slot,extra={"benchmark":"benchmarks/public_exact_v1.jsonl","base_scores":scores,"selection":"lowest base accuracy"})
    post_st,post_resp=(None,{"skipped_duplicate":True}) if dup else post_json(TRANSPORT,canonical(claim))
    print(json.dumps({"phase":"claim","family":family,"hash":cairn_hash(claim),"status":post_st,"resp":post_resp}),flush=True)
    # manual LoRA train on weakest family examples
    class LoRALinear(torch.nn.Module):
        def __init__(self, base, r=8, alpha=16):
            super().__init__(); self.base=base; self.r=r; self.scale=alpha/r
            for p in base.parameters(): p.requires_grad=False
            self.a=torch.nn.Parameter(torch.randn(r,base.in_features)*0.01); self.b=torch.nn.Parameter(torch.zeros(base.out_features,r))
        def forward(self,x):
            y=self.base(x); return y + (x @ self.a.T @ self.b.T) * self.scale
    cnt=0
    for m in model.modules():
        for name in ["q_proj","v_proj"]:
            if hasattr(m,name):
                lin=getattr(m,name)
                if isinstance(lin,torch.nn.Linear): setattr(m,name,LoRALinear(lin)); cnt+=1
    train=[r for r in rows if r["family"]==family]
    params=[p for p in model.parameters() if p.requires_grad]; opt=torch.optim.AdamW(params,lr=2e-4)
    model.train(); logf=open(ROOT/"results"/"specialist_train.jsonl","a"); steps=10
    for step in range(1,steps+1):
        r=train[(step-1)%len(train)]; text=f"User: {r['prompt']}\nAssistant: {r['answer']}"
        enc=tok(text,return_tensors="pt",truncation=True,max_length=160); out=model(**enc,labels=enc["input_ids"])
        opt.zero_grad(); out.loss.backward(); opt.step()
        rec={"step":step,"loss":round(float(out.loss.item()),4),"family":family,"base":BASE,"seed":SEED,"lora_layers":cnt,"elapsed_s":round(time.time()-t0,1)}
        print(json.dumps(rec),flush=True); logf.write(json.dumps(rec)+"\n"); logf.flush()
    save=ROOT/"results"/f"specialist_qwen25_05b_{family}_lora.pt"; lora_sd={k:v.detach().cpu() for k,v in model.state_dict().items() if k.endswith(".a") or k.endswith(".b") or ".lora" in k}
    torch.save({"state_dict":lora_sd,"base":BASE,"family":family,"seed":SEED,"lora_layers":cnt},save)
    out={"schema":"holoio/specialist_claims/1","generated_at_unix":int(time.time()),"machine":MACHINE,"base":BASE,"family":family,"seed":SEED,
         "benchmark":"benchmarks/public_exact_v1.jsonl","scores":scores,"claim":{"base":BASE,"family":family,"seed":SEED,"hash":cairn_hash(claim),"cairn":claim},
         "post_status":post_st,"post_response":post_resp,"training":{"steps":steps,"lora_layers":cnt,"adapter":str(save.relative_to(ROOT)),"loss_last":rec["loss"],"status":"trained_bounded"},
         "status":"active_scored_claimed_trained","note":"withdrew earlier knowledge-citation coverage-based claim; picked by lowest base accuracy on public exact benchmark","all_checks_true":bool(not dup and post_st==200 and post_resp.get("ok"))}
    OUT.write_text(json.dumps(out,indent=2)); print(json.dumps({"done":True,"family":family,"claim_hash":out["claim"]["hash"],"post":post_resp,"scores":scores,"loss_last":rec["loss"],"adapter":out["training"]["adapter"]}),flush=True)
if __name__=="__main__": main()
