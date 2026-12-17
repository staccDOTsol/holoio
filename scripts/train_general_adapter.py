#!/usr/bin/env python3
"""Train a general (mixed-category) LoRA adapter for GenKnowSub on a base model."""
from __future__ import annotations
import argparse, hashlib, json, os, pathlib, random, sys, time
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "scripts"))
import train_hfindex_specialists as T

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="Qwen/Qwen3.5-0.8B")
    ap.add_argument("--out-dir", default="/workspace/general/qwen3.5-0.8b")
    ap.add_argument("--seed", type=int, default=9301)
    ap.add_argument("--steps", type=int, default=300)
    ap.add_argument("--batch", type=int, default=1)
    ap.add_argument("--lr", type=float, default=5e-5)
    ap.add_argument("--rank", type=int, default=8)
    ap.add_argument("--alpha", type=float, default=16.0)
    a = ap.parse_args()
    import torch, torch.nn as nn, torch.nn.functional as F
    os.environ.setdefault("USE_HUB_KERNELS", "0")
    from transformers import AutoTokenizer, AutoModelForCausalLM
    from safetensors.numpy import save_file
    torch.manual_seed(a.seed)
    if torch.cuda.is_available():
        torch.backends.cuda.matmul.allow_tf32 = True
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    dur = time.time()
    print(json.dumps({"phase":"load","model":a.model,"device":str(device)}), flush=True)
    tok = AutoTokenizer.from_pretrained(a.model, trust_remote_code=True)
    if tok.pad_token is None: tok.pad_token = tok.eos_token
    model = AutoModelForCausalLM.from_pretrained(a.model, torch_dtype=torch.bfloat16, trust_remote_code=True)
    model.to(device).eval()
    rng = random.Random(a.seed)
    train_pool = []
    for cat in T.CATEGORIES:
        crng = random.Random(a.seed + 1777 + sum(map(ord, cat)))
        for _ in range(40):
            train_pool.append(T.gen_example(crng, cat))
    wraps = T.make_lora_model(torch, nn, F, model, r=a.rank, alpha=a.alpha)
    params = []
    for w in wraps: params.extend([w[4].a, w[4].b])
    opt = torch.optim.AdamW(params, lr=a.lr, weight_decay=0.01)
    model.train(); step = 0; losses = []
    while step < a.steps:
        batch = [train_pool[rng.randrange(len(train_pool))] for _ in range(a.batch)]
        encd = []
        for prompt, ans in batch:
            p = T.chat_prompt(tok, prompt)
            ids_p = tok(p, add_special_tokens=False)["input_ids"]
            ids_a = tok(str(ans), add_special_tokens=False)["input_ids"] + [tok.eos_token_id]
            encd.append((ids_p, ids_a))
        maxlen = max(len(p)+len(x) for p,x in encd)
        input_ids = torch.full((len(encd), maxlen), tok.pad_token_id, dtype=torch.long)
        labels = torch.full((len(encd), maxlen), -100, dtype=torch.long)
        attn = torch.zeros((len(encd), maxlen), dtype=torch.long)
        for i,(p,x) in enumerate(encd):
            seq = p + x
            input_ids[i,:len(seq)] = torch.tensor(seq); labels[i,len(p):len(seq)] = torch.tensor(x); attn[i,:len(seq)] = 1
        input_ids=input_ids.to(device); labels=labels.to(device); attn=attn.to(device)
        out = model(input_ids=input_ids, attention_mask=attn, labels=labels)
        loss = out.loss
        opt.zero_grad(); loss.backward(); torch.nn.utils.clip_grad_norm_(params, 1.0); opt.step()
        step += 1; losses.append(float(loss.item()))
        if step % 25 == 0 or step == a.steps:
            print(json.dumps({"phase":"train","step":step,"loss":round(losses[-1],5)}), flush=True)
    model.eval()
    cdir = pathlib.Path(a.out_dir); cdir.mkdir(parents=True, exist_ok=True)
    tensors = {}; modules = []
    for name, parent, child, orig, lora in wraps:
        key = name.replace(".","/"); modules.append(name)
        tensors[key+".a"] = lora.a.detach().cpu().float().numpy().astype("float32")
        tensors[key+".b"] = lora.b.detach().cpu().float().numpy().astype("float32")
    sf = cdir / "adapter.safetensors"; save_file(tensors, str(sf))
    sha = hashlib.sha256(sf.read_bytes()).hexdigest()
    man = {"schema":"holoio/specialist_lora/1","base":a.model,"hfindex_category":"general","is_general":True,
           "seed":a.seed,"rank":a.rank,"alpha":a.alpha,"scale":2.0,"modules":modules,
           "steps":a.steps,"batch":a.batch,"lr":a.lr,"loss_first":round(losses[0],5),"loss_last":round(losses[-1],5),
           "adapter_sha256":sha,"note":"general mixed-category adapter for GenKnowSub subtraction"}
    (cdir/"manifest.json").write_text(json.dumps(man, indent=1))
    print(json.dumps({"done":True,"out_dir":str(cdir),"adapter_sha256":sha,"modules":len(modules),"elapsed_s":round(time.time()-dur,1)}), flush=True)

if __name__ == "__main__": main()
