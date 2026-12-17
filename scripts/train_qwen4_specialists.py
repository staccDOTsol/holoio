#!/usr/bin/env python3
"""Train 15 category PEFT LoRA specialists on Qwen/Qwen4-35B-A3B (bf16, multi-GPU)."""
from __future__ import annotations

import argparse, gc, hashlib, json, os, pathlib, random, sys, time

os.environ.setdefault("USE_HUB_KERNELS", "0")
import torch

# transformers 5.27 uses device prop memory_clock_rate absent in torch 2.8 C extension
_orig_props = torch.cuda.get_device_properties

class _PropsShim:
    def __init__(self, p): self._p = p
    def __getattr__(self, k):
        if k == "memory_clock_rate":
            return 1_500_000
        if k == "memory_bus_width":
            return 512
        return getattr(self._p, k)

if os.environ.get("HOLO_QWEN4_SHIM", "1") == "1":
    torch.cuda.get_device_properties = lambda device=None: _PropsShim(_orig_props(device))

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import train_hfindex_specialists as T  # noqa: E402

def _reset_lora(model):
    with torch.no_grad():
        for n, p in model.named_parameters():
            if "lora_" not in n:
                continue
            if "lora_A" in n or "lora_a" in n:
                torch.nn.init.kaiming_uniform_(p, a=5 ** 0.5)
            else:
                torch.nn.init.zeros_(p)

def _eval(tok, model, items, device, max_new=14, disable_adapter=False):
    was_training = model.training
    model.eval()
    ok = 0
    samples = []
    prev_side = getattr(tok, "padding_side", "right")
    for prompt, ans in items:
        text = tok.apply_chat_template([{"role": "user", "content": prompt}], tokenize=False, add_generation_prompt=True)
        enc = tok(text, return_tensors="pt", truncation=True, max_length=512).to(device)
        with torch.inference_mode():
            if disable_adapter:
                with model.disable_adapter():
                    out = model.generate(**enc, max_new_tokens=max_new, do_sample=False, pad_token_id=tok.pad_token_id)
            else:
                out = model.generate(**enc, max_new_tokens=max_new, do_sample=False, pad_token_id=tok.pad_token_id)
        got = tok.decode(out[0][enc["input_ids"].shape[1]:], skip_special_tokens=True).strip()
        pred = got.splitlines()[0].strip() if got else ""
        good = pred.lower() == str(ans).strip().lower()
        ok += int(good)
        if len(samples) < 4:
            samples.append({"prompt": prompt[:90], "want": ans, "got": pred[:60], "ok": good})
    if was_training:
        model.train()
    return round(ok / max(1, len(items)), 4), ok, len(items), samples

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="Qwen/Qwen4-35B-A3B")
    ap.add_argument("--out-dir", default="/workspace/specialists/qwen4-35b-a3b")
    ap.add_argument("--categories", default=",".join(T.CATEGORIES))
    ap.add_argument("--seed", type=int, default=8401)
    ap.add_argument("--steps", type=int, default=120)
    ap.add_argument("--batch", type=int, default=2)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--rank", type=int, default=8)
    ap.add_argument("--alpha", type=float, default=16.0)
    ap.add_argument("--train-n", type=int, default=140)
    ap.add_argument("--eval-n", type=int, default=12)
    ap.add_argument("--max-new", type=int, default=14)
    a = ap.parse_args()

    from transformers import AutoTokenizer, AutoModelForImageTextToText
    from peft import LoraConfig, get_peft_model

    torch.manual_seed(a.seed)
    device = torch.device("cuda")
    t0 = time.time()
    print(json.dumps({"phase": "load", "model": a.model}), flush=True)
    tok = AutoTokenizer.from_pretrained(a.model, trust_remote_code=True)
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token
    _maxmem = {i: "88GiB" for i in range(torch.cuda.device_count())}
    _maxmem["cpu"] = "0GiB"
    base = AutoModelForImageTextToText.from_pretrained(a.model, trust_remote_code=True, device_map="auto", max_memory=_maxmem, dtype=torch.bfloat16)
    print(json.dumps({"phase": "device_map", "gpus": torch.cuda.device_count(), "map_tail": str(getattr(base, "hf_device_map", {}))[-300:]}), flush=True)
    print(json.dumps({"phase": "loaded", "elapsed_s": round(time.time() - t0, 1)}), flush=True)

    target_names = []
    for n, mod in base.named_modules():
        if not isinstance(mod, torch.nn.Linear):
            continue
        if ".experts." in n or ".visual" in n or n.startswith("mtp.") or ".ple." in n:
            continue
        if any(k in n for k in (".self_attn.", ".linear_attn.", ".shared_expert", ".shared_expert_gate")) or n.endswith(".mlp.gate"):
            target_names.append(n)
    print(json.dumps({"phase": "targets", "count": len(target_names), "sample": target_names[:8]}), flush=True)
    if not target_names:
        raise SystemExit("no LoRA target modules found")

    lcfg = LoraConfig(r=a.rank, lora_alpha=a.alpha, lora_dropout=0.0, bias="none", target_modules=target_names, task_type=None)
    model = get_peft_model(base, lcfg)
    model.train()
    opt_params = [p for p in model.parameters() if p.requires_grad]
    print(json.dumps({"phase": "peft", "trainable_params": sum(p.numel() for p in opt_params)}), flush=True)

    outdir = pathlib.Path(a.out_dir); outdir.mkdir(parents=True, exist_ok=True)
    summary_path = outdir / "summary.json"
    results = []
    for category in [c.strip() for c in a.categories.split(",") if c.strip()]:
        ct0 = time.time()
        trng = random.Random(a.seed + (sum(map(ord, category)) * 1009))
        erng = random.Random(a.seed + 700000 + (sum(map(ord, category)) * 1009))
        train_items = [T.gen_example(trng, category) for _ in range(a.train_n)]
        ev_items = [T.gen_example(erng, category) for _ in range(a.eval_n)]
        _reset_lora(model)
        model.eval()
        base_acc, base_ok, n_eval, base_samples = _eval(tok, model, ev_items, device, a.max_new, disable_adapter=True)
        print(json.dumps({"phase": "base_eval", "category": category, "acc": base_acc, "ok": base_ok, "n": n_eval, "elapsed_s": round(time.time() - ct0, 1)}), flush=True)
        # encode train data
        encoded = []
        for prompt, ans in train_items:
            p = tok.apply_chat_template([{"role": "user", "content": prompt}], tokenize=False, add_generation_prompt=True)
            ids_p = tok(p, add_special_tokens=False)["input_ids"]
            ids_a = tok(str(ans), add_special_tokens=False)["input_ids"] + [tok.eos_token_id]
            encoded.append((ids_p, ids_a))
        opt = torch.optim.AdamW(opt_params, lr=a.lr, weight_decay=0.01)
        model.train()
        order = list(range(len(encoded)))
        rng = random.Random(a.seed + 17 + sum(map(ord, category)))
        step = 0; losses = []
        while step < a.steps:
            rng.shuffle(order)
            for start in range(0, len(order), a.batch):
                if step >= a.steps:
                    break
                batch = [encoded[k] for k in order[start:start + a.batch]]
                maxlen = max(len(p) + len(x) for p, x in batch)
                input_ids = torch.full((len(batch), maxlen), tok.pad_token_id, dtype=torch.long)
                labels = torch.full((len(batch), maxlen), -100, dtype=torch.long)
                attn = torch.zeros((len(batch), maxlen), dtype=torch.long)
                for i, (p, x) in enumerate(batch):
                    seq = p + x
                    input_ids[i, :len(seq)] = torch.tensor(seq)
                    labels[i, len(p):len(seq)] = torch.tensor(x)
                    attn[i, :len(seq)] = 1
                input_ids = input_ids.to(device); labels = labels.to(device); attn = attn.to(device)
                opt.zero_grad(set_to_none=True)
                out = model(input_ids=input_ids, attention_mask=attn, labels=labels)
                loss = out.loss
                loss.backward()
                del out
                torch.nn.utils.clip_grad_norm_(opt_params, 1.0)
                opt.step()
                step += 1
                losses.append(float(loss.detach()))
                del loss, input_ids, labels, attn
                if step % 20 == 0 or step == a.steps:
                    print(json.dumps({"phase": "train", "category": category, "step": step, "loss": round(losses[-1], 5), "elapsed_s": round(time.time() - ct0, 1)}), flush=True)
        after_acc, after_ok, n_eval2, after_samples = _eval(tok, model, ev_items, device, a.max_new, disable_adapter=False)
        cdir = outdir / category; cdir.mkdir(parents=True, exist_ok=True)
        model.save_pretrained(str(cdir), selected_adapters=["default"])
        sf = cdir / "adapter_model.safetensors"
        if not sf.exists():
            cands = sorted(cdir.glob("*.safetensors"))
            if cands: sf = cands[0]
        adsha = hashlib.sha256(sf.read_bytes()).hexdigest() if sf.exists() else ""
        man = {
            "schema": "holoio/specialist_lora/1", "base": a.model, "hfindex_category": category,
            "seed": a.seed, "train_n": a.train_n, "eval_n": a.eval_n, "rank": a.rank, "alpha": a.alpha,
            "steps": a.steps, "batch": a.batch, "lr": a.lr,
            "loss_first": round(losses[0], 5) if losses else None,
            "loss_last": round(losses[-1], 5) if losses else None,
            "eval_base": {"acc": base_acc, "ok": base_ok, "n": n_eval},
            "eval_after": {"acc": after_acc, "ok": after_ok, "n": n_eval2},
            "improved": after_acc > base_acc,
            "adapter_sha256": adsha, "adapter_path": str(sf),
            "base_samples": base_samples, "after_samples": after_samples,
            "elapsed_s": round(time.time() - ct0, 1),
            "framework": "peft-lora-qwen4-bf16",
        }
        (cdir / "manifest.json").write_text(json.dumps(man, indent=1))
        results.append(man)
        print(json.dumps({"phase": "category_done", "category": category, "base_acc": base_acc, "after_acc": after_acc, "improved": man["improved"], "adapter_sha256": adsha[:16], "elapsed_s": man["elapsed_s"]}), flush=True)
        all_man = []
        for _d in sorted(outdir.iterdir()):
            _mp = _d / "manifest.json"
            if _d.is_dir() and _mp.exists():
                try: all_man.append(json.loads(_mp.read_text()))
                except Exception: pass
        summary = {"schema": "holoio/specialist_speedrun/1", "base": a.model, "seed": a.seed,
                   "categories": [r["hfindex_category"] for r in all_man],
                   "improved_count": sum(1 for r in all_man if r.get("improved")), "total": len(all_man),
                   "results": all_man, "elapsed_s": round(time.time() - t0, 1)}
        summary_path.write_text(json.dumps(summary, indent=1))
        del opt
        gc.collect()
        torch.cuda.empty_cache()
    print(json.dumps({"phase": "done", "categories": len(results), "improved": sum(1 for r in results if r["improved"]), "elapsed_s": round(time.time() - t0, 1)}), flush=True)

if __name__ == "__main__":
    main()
