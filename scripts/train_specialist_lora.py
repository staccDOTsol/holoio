#!/usr/bin/env python3
"""SPEC v0.31 specialist LoRA training on a claimed (base, family, seed).
Bounded trainer for AMD box: loads claimed base Qwen/Qwen3.5-0.8B, trains a small LoRA on
knowledge-citation examples, saves adapter + train log. No quantization; 10 steps smoke/start."""
from __future__ import annotations
import argparse, json, os, time
def main():
    ap=argparse.ArgumentParser(); ap.add_argument("--base",default="Qwen/Qwen3.5-0.8B"); ap.add_argument("--family",default="knowledge-citation"); ap.add_argument("--seed",type=int,default=8101); ap.add_argument("--steps",type=int,default=10); ap.add_argument("--save",default="results/specialist_qwen08_knowledge_citation_lora"); ap.add_argument("--log",default="results/specialist_train.jsonl"); ap.add_argument("--device",default="cpu"); a=ap.parse_args()
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    from peft import LoraConfig, get_peft_model
    torch.manual_seed(a.seed); torch.set_num_threads(os.cpu_count() or 8)
    tok=AutoTokenizer.from_pretrained(a.base, trust_remote_code=True)
    if tok.pad_token is None: tok.pad_token=tok.eos_token
    model=AutoModelForCausalLM.from_pretrained(a.base, torch_dtype=torch.float32, trust_remote_code=True)
    lcfg=LoraConfig(r=8,lora_alpha=16,lora_dropout=0.05,bias="none",task_type="CAUSAL_LM",target_modules=["q_proj","v_proj"])
    model=get_peft_model(model,lcfg); model.train()
    opt=torch.optim.AdamW([p for p in model.parameters() if p.requires_grad],lr=2e-4)
    examples=[("Cite the source for: Solana finalized slot semantics.","Source: Solana docs, commitment levels; finalized slots are rooted and irreversible."),
              ("Cite the source for: hfindex /bases meaning.","Source: holo-gw hfindex proxy /bases: base model counts n and specialized counts."),
              ("Cite the source for: HoloIO-2 seed 8008 score.","Source: results/eval_holoio2_seed8008.json: 394/436 = 90.37%."),
              ("Cite the source for: Ed25519 receipt pin key.","Source: docs/HOLOIO1_PUBKEY.json memo tx 4PQxcE6w... key f73172f0...")]*5
    logf=open(a.log,"a"); t0=time.time()
    for step in range(1,a.steps+1):
        q,t=examples[(step-1)%len(examples)]; text=f"User: {q}\nAssistant: {t}"
        enc=tok(text,return_tensors="pt",truncation=True,max_length=128)
        out=model(**enc,labels=enc["input_ids"])
        opt.zero_grad(); out.loss.backward(); opt.step()
        rec={"step":step,"loss":round(float(out.loss.item()),4),"elapsed_s":round(time.time()-t0,1),"base":a.base,"family":a.family,"seed":a.seed,"lora_r":8}
        print(json.dumps(rec),flush=True); logf.write(json.dumps(rec)+"\n"); logf.flush()
    os.makedirs(a.save,exist_ok=True); model.save_pretrained(a.save); tok.save_pretrained(a.save)
    print(json.dumps({"saved":a.save,"steps":a.steps,"base":a.base,"family":a.family,"seed":a.seed}),flush=True)
if __name__=="__main__": main()
