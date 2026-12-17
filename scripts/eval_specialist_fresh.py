#!/usr/bin/env python3
"""Score base vs trained LoRA specialist on fresh-seed public exact benchmark (seed 8202)."""
from __future__ import annotations
import json, pathlib, sys, time, torch
ROOT=pathlib.Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from scripts.select_specialist_family import load_benchmark, score_families
BASE="C:/Users/User/holoio/models/qwen25-05b"
TRAIN_BENCH=ROOT/"benchmarks"/"public_exact_v1.jsonl"
FRESH_BENCH=ROOT/"benchmarks"/"public_exact_fresh_8202.jsonl"
ADAPTER_BIG=ROOT/"results"/"specialist_qwen25_05b_citation_grounding_lora.pt"
ADAPTER_SMALL=ROOT/"results"/"specialist_qwen25_05b_citation_grounding_lora_small.pt"
OUT=ROOT/"results"/"specialist_fresh_eval.json"

class LoRALinear(torch.nn.Module):
    def __init__(self, base, r=8, alpha=16):
        super().__init__(); self.base=base; self.r=r; self.scale=alpha/r
        for p in base.parameters(): p.requires_grad=False
        self.a=torch.nn.Parameter(torch.zeros(r,base.in_features)); self.b=torch.nn.Parameter(torch.zeros(base.out_features,r))
    def forward(self,x):
        return self.base(x) + (x @ self.a.T @ self.b.T) * self.scale

def wrap(model):
    cnt=0
    for m in model.modules():
        for name in ["q_proj","v_proj"]:
            if hasattr(m,name) and isinstance(getattr(m,name), torch.nn.Linear):
                setattr(m,name,LoRALinear(getattr(m,name))); cnt+=1
    return cnt

def main():
    from transformers import AutoModelForCausalLM, AutoTokenizer
    torch.manual_seed(8101); torch.set_num_threads(8)
    # extract LoRA-only adapter from saved file
    raw=torch.load(ADAPTER_BIG,map_location="cpu",weights_only=False)
    lora={k:v for k,v in raw["state_dict"].items() if k.endswith(".a") or k.endswith(".b")}
    torch.save({"state_dict":lora,"base":BASE,"family":raw.get("family"),"seed":raw.get("seed"),"lora_layers":raw.get("lora_layers")},ADAPTER_SMALL)
    print(json.dumps({"phase":"extracted_lora","tensors":len(lora),"params":sum(v.numel() for v in lora.values()),"small_path":str(ADAPTER_SMALL)}),flush=True)
    tok=AutoTokenizer.from_pretrained(BASE)
    if tok.pad_token is None: tok.pad_token=tok.eos_token
    model=AutoModelForCausalLM.from_pretrained(BASE,torch_dtype=torch.float32); cnt=wrap(model)
    missing=model.load_state_dict(lora,strict=False)
    model.eval()
    samples=[]
    def gen(prompt):
        text=f"User: {prompt}\nAssistant: "
        inp=tok(text,return_tensors="pt",truncation=True,max_length=256)
        with torch.inference_mode(): out=model.generate(**inp,max_new_tokens=24,do_sample=False,pad_token_id=tok.pad_token_id)
        raw=tok.decode(out[0][inp["input_ids"].shape[1]:],skip_special_tokens=True)
        pred=raw.strip().split("\n")[0].strip()
        if len(samples)<12: samples.append({"prompt":prompt[:70],"raw":raw[:120],"pred":pred})
        return pred
    t0=time.time(); fresh=load_benchmark(FRESH_BENCH); train=load_benchmark(TRAIN_BENCH)
    base_fresh=score_families(fresh,gen)
    # load adapter weights into wrapped model (base was loaded before wrapping; base weights intact)
    res=model.load_state_dict(lora,strict=False)
    spec_fresh=score_families(fresh,gen)
    spec_train=score_families(train,gen)
    out={"schema":"holoio/specialist_fresh_eval/1","base":"Qwen/Qwen2.5-0.5B","family":"citation_grounding","fresh_seed":8202,
         "fresh_benchmark":"benchmarks/public_exact_fresh_8202.jsonl","train_benchmark":"benchmarks/public_exact_v1.jsonl",
         "base_fresh":base_fresh,"specialist_fresh":spec_fresh,"sample_predictions":samples,"specialist_train_bench":spec_train,
         "beats_base_fresh": spec_fresh["citation_grounding"]["ok"] > base_fresh["citation_grounding"]["ok"],
         "elapsed_s":round(time.time()-t0,1),"lora_layers":cnt,"adapter_params":sum(v.numel() for v in lora.values())}
    OUT.write_text(json.dumps(out,indent=2)); print(json.dumps(out),flush=True)
if __name__=="__main__": main()
