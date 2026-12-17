"""Train HOLOIO byte-native base on raw byte transcripts (MLX).

Usage:
  python -m holoio.train --steps 6000 --batch 64 --lr 6e-4 --seed 1 \
      --save results/holoio_phase1.safetensors --log results/train_phase1.jsonl
  python -m holoio.train --resume results/holoio_phase1.safetensors --steps 3000 ...
"""
from __future__ import annotations

import argparse
import json
import os
import time
import numpy as np
import mlx.core as mx
import mlx.nn as nn
import mlx.optimizers as optim

from .vocab import BOS, EOS, SEP, TASKS, TASKS_V2, CORPORA, TASK_NAMES, VOCAB_SIZE, DEFAULT_CFG
from .corpus import (
    MAX_LEN, MAX_LEN_V2, make_example, encode_example, pad_batch, fixed_eval_set,
    prompt_for, target_for, T_BT_MSG,
)
from .model import ByteLlama, DEFAULT_CFG, save_checkpoint, load_checkpoint


def make_batch(rng, batch, max_len=MAX_LEN, tasks=None):
    tasks = list(tasks) if tasks is not None else list(TASKS.values())
    seqs = []
    for _ in range(batch):
        task = tasks[int(rng.integers(0, len(tasks)))]
        src, tgt = make_example(rng, task)
        seqs.append(encode_example(task, src, tgt, max_len=max_len))
    return pad_batch(seqs, max_len)


def generate_batched(model, prompts, max_new=160, eos=EOS):
    """Greedy decode for prompts that all have the same length."""
    B = len(prompts)
    L = len(prompts[0])
    assert all(len(p) == L for p in prompts)
    cur = mx.array(np.array(prompts, dtype=np.int32))
    outs = [bytearray() for _ in range(B)]
    done = [False] * B
    for _ in range(max_new):
        logits = model(cur)
        nxt = mx.argmax(logits[:, -1, :], axis=-1)
        mx.eval(nxt)
        nxt_np = np.array(nxt, dtype=np.int32)
        for i in range(B):
            if done[i]:
                continue
            t = int(nxt_np[i])
            if t == eos:
                done[i] = True
            else:
                outs[i].append(t)
        if all(done):
            break
        cur = mx.concatenate([cur, mx.array(nxt_np[:, None])], axis=1)
    return [bytes(o) for o in outs]


def eval_exact(model, seed=2002, per_task=8, verbose=False, tasks=None):
    """Exact-match on held-out fixed-length prompts, grouped for batching."""
    items = fixed_eval_set(seed, per_task=per_task, tasks=tasks)
    groups = {}
    for task, src, tgt in items:
        prompt = prompt_for(task, src)
        groups.setdefault((task, len(prompt)), []).append((src, prompt, tgt))
    stats = {}
    for (task, _plen), group in groups.items():
        prompts = [p for _, p, _ in group]
        preds = generate_batched(model, prompts)
        for (src, _, tgt), pred in zip(group, preds):
            name = TASK_NAMES[task]
            s = stats.setdefault(name, {"ok": 0, "n": 0})
            s["n"] += 1
            if pred == tgt:
                s["ok"] += 1
            elif verbose:
                print("MISS", name, "src", src.hex(), "want", tgt.hex(), "got", pred.hex())
    total_ok = sum(s["ok"] for s in stats.values())
    total_n = sum(s["n"] for s in stats.values())
    acc = {k: round(v["ok"] / max(1, v["n"]), 4) for k, v in sorted(stats.items())}
    return {"overall": round(total_ok / max(1, total_n), 4), "per_task": acc,
            "ok": total_ok, "n": total_n}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--steps", type=int, default=6000)
    ap.add_argument("--batch", type=int, default=64)
    ap.add_argument("--lr", type=float, default=6e-4)
    ap.add_argument("--end-lr", type=float, default=2e-5)
    ap.add_argument("--warmup", type=int, default=200)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--data-seed", type=int, default=1001)
    ap.add_argument("--resume", default=None)
    ap.add_argument("--save", default="results/holoio.safetensors")
    ap.add_argument("--save-every", type=int, default=1000)
    ap.add_argument("--eval-every", type=int, default=1000)
    ap.add_argument("--eval-per-task", type=int, default=8)
    ap.add_argument("--log", default="results/train.jsonl")
    ap.add_argument("--max-len", type=int, default=None)
    ap.add_argument("--corpus", choices=["v1", "v2"], default="v1")
    ap.add_argument("--dim", type=int, default=256)
    ap.add_argument("--layers", type=int, default=6)
    ap.add_argument("--heads", type=int, default=4)
    ap.add_argument("--kv-heads", type=int, default=4)
    ap.add_argument("--ff", type=int, default=768)
    args = ap.parse_args()
    max_len = args.max_len or (MAX_LEN_V2 if args.corpus == "v2" else MAX_LEN)
    tasks = list(CORPORA[args.corpus].values())

    os.makedirs(os.path.dirname(args.save) or ".", exist_ok=True)
    os.makedirs(os.path.dirname(args.log) or ".", exist_ok=True)

    if args.resume:
        model, _, meta = load_checkpoint(args.resume)
        print(f"resumed from {args.resume} meta={meta}", flush=True)
    else:
        cfg = dict(DEFAULT_CFG, dim=args.dim, n_layers=args.layers, n_heads=args.heads,
                   n_kv_heads=args.kv_heads, ff_dim=args.ff, max_len=max_len)
        model = ByteLlama(cfg)
        mx.eval(model.parameters())
    print(f"params={model.nparams():,} steps={args.steps} batch={args.batch} lr={args.lr} corpus={args.corpus} max_len={max_len}", flush=True)

    opt = optim.AdamW(learning_rate=args.lr, weight_decay=0.01)
    opt.init(model.parameters())

    def loss_fn(m, xb, yb, mb):
        logits = m(xb)
        V = logits.shape[-1]
        losses = nn.losses.cross_entropy(
            logits.reshape(-1, V), yb.reshape(-1), reduction="none"
        ).reshape(yb.shape)
        return (losses * mb).sum() / mx.maximum(mb.sum(), 1.0)

    lg = nn.value_and_grad(model, loss_fn)
    rng = np.random.default_rng(args.data_seed + args.seed * 7919)
    logf = open(args.log, "a")
    t0 = time.time()
    ema = None
    for step in range(1, args.steps + 1):
        # lr schedule: linear warmup + cosine decay
        if step <= args.warmup:
            lr = args.lr * step / max(1, args.warmup)
        else:
            prog = min(1.0, (step - args.warmup) / max(1, args.steps - args.warmup))
            lr = args.end_lr + 0.5 * (args.lr - args.end_lr) * (1 + np.cos(np.pi * prog))
        opt.learning_rate = mx.array(lr)
        xb, yb, mb = make_batch(rng, args.batch, max_len, tasks)
        xb, yb, mb = mx.array(xb), mx.array(yb), mx.array(mb)
        loss, grads = lg(model, xb, yb, mb)
        grads, _gn = optim.clip_grad_norm(grads, 1.0)
        opt.update(model, grads)
        mx.eval(loss, opt.state)
        lv = float(loss)
        ema = lv if ema is None else 0.95 * ema + 0.05 * lv
        if step % 100 == 0:
            rec = {"step": step, "loss": round(lv, 4), "ema": round(ema, 4),
                   "lr": round(lr, 7), "elapsed_s": round(time.time() - t0, 1)}
            print(json.dumps(rec), flush=True)
            logf.write(json.dumps(rec) + "\n"); logf.flush()
        if args.eval_every and step % args.eval_every == 0:
            ev = eval_exact(model, seed=2002, per_task=args.eval_per_task, tasks=tasks)
            ev["step"] = step
            ev["kind"] = "eval_exact"
            print("EVAL", json.dumps(ev), flush=True)
            logf.write(json.dumps(ev) + "\n"); logf.flush()
        if args.save_every and (step % args.save_every == 0 or step == args.steps):
            save_checkpoint(args.save, model, metadata={
                "step": step, "loss": round(lv, 4), "seed": args.seed,
                "data_seed": args.data_seed, "train_steps": args.steps,
                "corpus": args.corpus, "max_len": max_len,
            })
            print(f"saved {args.save} at step {step}", flush=True)
    logf.close()


if __name__ == "__main__":
    main()
