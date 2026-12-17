"""Run HOLOIO-2 held-out exact eval on the AMD Radeon GPU via torch-directml.

Mirrors holoio/eval.py eval_exact_full (greedy byte decode, fixed_eval_set) so the
Mac MLX headline can be cross-checked on AMD without loading either Mac.
"""
from __future__ import annotations
import argparse, json, os, sys, time
import torch
import torch_directml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from holoio.torch_model import TorchByteLlama
from holoio.st import load_file, load_metadata
from holoio.vocab import CORPORA, TASK_NAMES
from holoio.corpus import fixed_eval_set, prompt_for


def eval_exact_full(model, device, seed=3003, per_task=40, tasks=None):
    items = fixed_eval_set(seed, per_task=per_task, tasks=tasks)
    groups = {}
    for task, src, tgt in items:
        prompt = prompt_for(task, src)
        groups.setdefault((task, len(prompt)), []).append((src, prompt, tgt))
    stats = {}
    misses = []
    for (task, _plen), group in groups.items():
        prompts = [p for _, p, _ in group]
        max_new = max(76, max(len(t) for _, _, t in group) + 2)
        cur = torch.tensor(prompts, dtype=torch.long, device=device)
        outs = [bytearray() for _ in prompts]
        done = [False] * len(prompts)
        for _ in range(max_new):
            with torch.no_grad():
                logits = model(cur)
            nxt = logits[:, -1, :].argmax(-1).cpu().tolist()
            for i, t in enumerate(nxt):
                if done[i]:
                    continue
                if t == 258:  # EOS from holoio.vocab
                    done[i] = True
                else:
                    outs[i].append(t)
            if all(done):
                break
            cur = torch.cat([cur, torch.tensor(nxt, dtype=torch.long, device=device)[:, None]], dim=1)
        for (src, _, tgt), pred_b in zip(group, outs):
            pred = bytes(pred_b)
            name = TASK_NAMES[task]
            s = stats.setdefault(name, {"ok": 0, "n": 0})
            s["n"] += 1
            if pred == tgt:
                s["ok"] += 1
            elif len(misses) < 30:
                misses.append({"task": name, "src": src.hex(), "want": tgt.hex(), "got": pred.hex()})
    total_ok = sum(s["ok"] for s in stats.values())
    total_n = sum(s["n"] for s in stats.values())
    return {
        "overall": round(total_ok / max(1, total_n), 4), "ok": total_ok, "n": total_n,
        "per_task": {k: {"ok": v["ok"], "n": v["n"], "acc": round(v["ok"] / max(1, v["n"]), 4)} for k, v in sorted(stats.items())},
        "sample_misses": misses,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--checkpoint", default="results/holoio2_amd_polish2.safetensors")
    ap.add_argument("--corpus", default="v2")
    ap.add_argument("--seed", type=int, default=3003)
    ap.add_argument("--per-task", type=int, default=40)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    t0 = time.time()
    device = torch_directml.device()
    tensors = load_file(args.checkpoint)
    meta = load_metadata(args.checkpoint)
    cfg = json.loads(meta["config"])
    model = TorchByteLlama(cfg).to(device)
    missing = model.load_holoio_tensors(tensors)
    model.eval()
    print("device", device, "params", sum(p.numel() for p in model.parameters()), "missing", missing[:3], flush=True)
    tasks = list(CORPORA[args.corpus].values())
    res = {"checkpoint": args.checkpoint, "backend": "torch-directml", "device": str(device),
           "meta": dict(meta), "params": sum(p.numel() for p in model.parameters()), "corpus": args.corpus}
    res["heldout_exact"] = eval_exact_full(model, device, seed=args.seed, per_task=args.per_task, tasks=tasks)
    res["heldout_seed"] = args.seed
    res["elapsed_s"] = round(time.time() - t0, 1)
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w") as f:
        json.dump(res, f, indent=2)
    print(json.dumps({"seed": args.seed, "overall": res["heldout_exact"]["overall"], "ok": res["heldout_exact"]["ok"], "n": res["heldout_exact"]["n"], "elapsed_s": res["elapsed_s"], "per_task": res["heldout_exact"]["per_task"]}), flush=True)

if __name__ == "__main__":
    main()
