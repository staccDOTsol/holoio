"""AMD Radeon GPU training/polish via torch-directml for HOLOIO-2.

Run on AMD (Windows) with C:\\Users\\User\\holoio\\.venv-gpu\\Scripts\\python.exe:
  python scripts/amd_directml_polish.py --checkpoint results/holoio2_phase1.safetensors \
      --steps 600 --save results/holoio2_amd_polish.safetensors
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import numpy as np
import torch
import torch.nn.functional as F

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from holoio.torch_model import TorchByteLlama
from holoio.st import load_file, load_metadata, save_file
from holoio.vocab import CORPORA, TASKS_V2, T_ECHO, T_FRAME, T_DNS_Q, T_HTTP_REQ, T_HTTP_RESP, T_BT_EXT, T_CTX, T_BT_HS, T_BT_MSG, VOCAB_SIZE
from holoio.corpus import make_example, encode_example, pad_batch, MAX_LEN_V2


def build_batch(rng, batch, max_len):
    # targeted mixture for weak HOLOIO-2 v2 tasks
    weights = [(T_DNS_Q, 0.22), (T_HTTP_RESP, 0.26), (T_FRAME, 0.14), (T_CTX, 0.18),
               (T_ECHO, 0.05), (T_HTTP_REQ, 0.05), (T_BT_EXT, 0.05), (T_BT_HS, 0.025), (T_BT_MSG, 0.025)]
    tasks = [t for t, _ in weights]; probs = np.array([w for _, w in weights]); probs /= probs.sum()
    seqs = []
    for _ in range(batch):
        t = int(rng.choice(tasks, p=probs))
        src, tgt = make_example(rng, t)
        if t == T_DNS_Q:
            # harder/longer dns label sets
            src, tgt = make_example(rng, t)
        seqs.append(encode_example(t, src, tgt, max_len=max_len))
    return pad_batch(seqs, max_len)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--checkpoint", default="results/holoio2_phase1.safetensors")
    ap.add_argument("--save", default="results/holoio2_amd_polish.safetensors")
    ap.add_argument("--steps", type=int, default=600)
    ap.add_argument("--batch", type=int, default=16)
    ap.add_argument("--lr", type=float, default=8e-5)
    ap.add_argument("--seed", type=int, default=4242)
    ap.add_argument("--device", default="dml")
    ap.add_argument("--log", default="results/amd_directml_train.jsonl")
    args = ap.parse_args()

    if args.device == "dml":
        import torch_directml
        device = torch_directml.device()
    else:
        device = torch.device(args.device)
    tensors = load_file(args.checkpoint)
    meta = load_metadata(args.checkpoint)
    cfg = json.loads(meta["config"])
    max_len = int(cfg.get("max_len", MAX_LEN_V2))
    model = TorchByteLlama(cfg).to(device)
    missing = model.load_holoio_tensors(tensors)
    print("device", device, "params", sum(p.numel() for p in model.parameters()),
          "missing", missing[:5], "max_len", max_len, flush=True)
    opt = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=0.01)
    rng = np.random.default_rng(args.seed)
    logf = open(args.log, "a")
    t0 = time.time()
    for step in range(1, args.steps + 1):
        prog = step / args.steps
        lr = 5e-6 + 0.5 * (args.lr - 5e-6) * (1 + np.cos(np.pi * prog))
        for g in opt.param_groups:
            g["lr"] = lr
        xb, yb, mb = build_batch(rng, args.batch, max_len)
        x = torch.from_numpy(xb.astype(np.int64)).to(device)
        y = torch.from_numpy(yb.astype(np.int64)).to(device)
        m = torch.from_numpy(mb.astype(np.float32)).to(device)
        logits = model(x)
        losses = F.cross_entropy(logits.reshape(-1, logits.shape[-1]), y.reshape(-1), reduction="none").reshape(y.shape)
        loss = (losses * m).sum() / m.sum().clamp(min=1.0)
        opt.zero_grad()
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        opt.step()
        if step % 20 == 0:
            rec = {"step": step, "loss": round(float(loss.item()), 5), "lr": round(lr, 7),
                   "elapsed_s": round(time.time() - t0, 1), "samples_per_s": round(step * args.batch / (time.time() - t0), 2)}
            print(json.dumps(rec), flush=True); logf.write(json.dumps(rec) + "\n"); logf.flush()
        if step % 150 == 0 or step == args.steps:
            out_tensors = {}
            sd = model.state_dict()
            for k, v in sd.items():
                out_tensors[k] = v.detach().cpu().float().numpy()
            meta2 = dict(meta)
            meta2.update({"amd_directml_steps": str(step), "amd_directml_from": os.path.basename(args.checkpoint),
                          "amd_directml_device": str(device), "amd_directml_lr": str(args.lr)})
            save_file(out_tensors, args.save, metadata=meta2)
            print("saved", args.save, "at step", step, flush=True)
    logf.close()


if __name__ == "__main__":
    main()
