"""Targeted byte-echo polish: fixes the learned double-byte run duplication glitch.

Loads a trained HOLOIO checkpoint, trains on a mix of 50% normal I/O tasks and
50% echo examples with planted double-byte pairs, then saves a new checkpoint.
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

from .vocab import BOS, EOS, SEP, TASKS, T_ECHO, T_FRAME
from .corpus import MAX_LEN, make_example, encode_example, pad_batch
from .model import load_checkpoint, save_checkpoint
from .train import eval_exact


def echo_with_pairs(rng, n_pairs=None):
    n = int(rng.integers(12, 49))
    buf = bytearray(rng.integers(0, 256, n, dtype=np.uint8).tobytes())
    if n_pairs is None:
        n_pairs = int(rng.integers(1, 4))
    for _ in range(n_pairs):
        pos = int(rng.integers(0, n - 1))
        buf[pos + 1] = buf[pos]
    return bytes(buf), bytes(buf)


def frame_with_pairs(rng):
    n_pairs = int(rng.integers(1, 4))
    src, _ = echo_with_pairs(rng, n_pairs=n_pairs)
    src = src[:32] if len(src) <= 32 else src[:32]
    return src, bytes([len(src)]) + src


def make_polish_batch(rng, batch, max_len=MAX_LEN):
    tasks = list(TASKS.values())
    seqs = []
    for _ in range(batch):
        r = rng.random()
        if r < 0.35:
            src, tgt = echo_with_pairs(rng)
            seqs.append(encode_example(T_ECHO, src, tgt))
        elif r < 0.70:
            src, tgt = frame_with_pairs(rng)
            seqs.append(encode_example(T_FRAME, src, tgt))
        else:
            task = tasks[int(rng.integers(0, len(tasks)))]
            src, tgt = make_example(rng, task)
            seqs.append(encode_example(task, src, tgt))
    return pad_batch(seqs, max_len)


def echo_stress(model, seed=9999, n=200):
    """Greedy echo test on payloads guaranteed to contain double-byte pairs."""
    from .train import generate_batched
    from .corpus import prompt_for
    rng = np.random.default_rng(seed)
    by_len = {}
    for _ in range(n):
        src, _ = echo_with_pairs(rng)
        by_len.setdefault(len(src), []).append(src)
    ok = 0; tot = 0
    for L, items in by_len.items():
        prompts = [prompt_for(T_ECHO, s) for s in items]
        preds = generate_batched(model, prompts)
        for s, p in zip(items, preds):
            ok += (p == s); tot += 1
    return ok, tot


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--resume", required=True)
    ap.add_argument("--steps", type=int, default=1500)
    ap.add_argument("--batch", type=int, default=64)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--save", required=True)
    ap.add_argument("--log", default="results/polish.jsonl")
    args = ap.parse_args()

    model, _, _ = load_checkpoint(args.resume)
    print("loaded", args.resume, "step-echo stress before:", echo_stress(model), flush=True)
    opt = optim.AdamW(learning_rate=args.lr, weight_decay=0.01)
    opt.init(model.parameters())

    def loss_fn(m, xb, yb, mb):
        logits = m(xb)
        V = logits.shape[-1]
        losses = nn.losses.cross_entropy(logits.reshape(-1, V), yb.reshape(-1), reduction="none").reshape(yb.shape)
        return (losses * mb).sum() / mx.maximum(mb.sum(), 1.0)

    lg = nn.value_and_grad(model, loss_fn)
    rng = np.random.default_rng(777)
    logf = open(args.log, "a")
    t0 = time.time()
    for step in range(1, args.steps + 1):
        prog = step / args.steps
        lr = 5e-6 + 0.5 * (args.lr - 5e-6) * (1 + np.cos(np.pi * prog))
        opt.learning_rate = mx.array(lr)
        xb, yb, mb = make_polish_batch(rng, args.batch)
        xb, yb, mb = mx.array(xb), mx.array(yb), mx.array(mb)
        loss, grads = lg(model, xb, yb, mb)
        grads, _ = optim.clip_grad_norm(grads, 1.0)
        opt.update(model, grads)
        mx.eval(loss, opt.state)
        if step % 100 == 0:
            rec = {"step": step, "loss": round(float(loss), 5), "lr": round(lr, 7), "elapsed_s": round(time.time() - t0, 1)}
            print(json.dumps(rec), flush=True); logf.write(json.dumps(rec) + "\n"); logf.flush()
        if step % 500 == 0 or step == args.steps:
            ev = eval_exact(model, seed=2002, per_task=12)
            es = echo_stress(model, seed=9999, n=120)
            rec = {"step": step, "eval": ev, "echo_stress": f"{es[0]}/{es[1]}", "kind": "polish_eval"}
            print("POLISH_EVAL", json.dumps(rec), flush=True)
            logf.write(json.dumps(rec) + "\n"); logf.flush()
            save_checkpoint(args.save, model, metadata={"polish_from": os.path.basename(args.resume), "polish_step": step})
    logf.close()
    print("saved", args.save)


if __name__ == "__main__":
    main()
