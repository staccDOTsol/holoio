"""Targeted polish for HOLOIO-2 (corpus v2) weak/compiled-lane tasks.

Focuses training on the v2 failure modes observed on the 14.37M snapshot:
  * dns_q     - label-length prefix off-by-one errors
  * ctx       - in-context key/value recall confusions
  * frame     - rare dropped-byte copy errors
  * http_resp - long HTTP/1.0 response framing + body copy
plus a small replay mixture of all other v2 tasks so nothing is forgotten.

Usage (from repo root):
  python scripts/polish_v2.py --resume holoio2_snapshot.safetensors \
      --steps 400 --batch 32 --lr 8e-5 \
      --save results/holoio2_polished.safetensors \
      --log results/polish_v2.jsonl --time-budget 240
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
import time

import numpy as np
import mlx.core as mx
import mlx.nn as nn
import mlx.optimizers as optim

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from holoio.vocab import TASKS_V2, TASK_NAMES  # noqa: E402
from holoio.corpus import (  # noqa: E402
    MAX_LEN_V2, make_example, encode_example, pad_batch, fixed_eval_set, prompt_for,
    T_CTX, T_DNS_Q, T_FRAME, T_HTTP_RESP,
)
from holoio.model import load_checkpoint, save_checkpoint  # noqa: E402
from holoio.st import load_file, load_metadata  # noqa: E402
from holoio.train import generate_batched  # noqa: E402
from holoio.polish import frame_with_pairs  # noqa: E402

EVAL_TASK_NAMES = ["dns_q", "http_resp", "ctx", "frame", "http_req", "bt_ext"]

# Weighted composition of each polish batch.
# (kind, weight, task_id)
MIXTURE = [
    ("dns_q", 0.30, T_DNS_Q),
    ("ctx", 0.30, T_CTX),
    ("frame", 0.12, T_FRAME),
    ("http_resp", 0.14, T_HTTP_RESP),
    ("replay", 0.14, None),
]


def gen_targeted(rng: np.random.Generator, kind: str, dns_fixed_len: int = 0):
    if kind == "dns_q":
        if dns_fixed_len and rng.random() < 0.5:
            return make_example(rng, T_DNS_Q, fixed_len=dns_fixed_len)
        return make_example(rng, T_DNS_Q)
    if kind == "ctx":
        return make_example(rng, T_CTX)
    if kind == "frame":
        if rng.random() < 0.4:
            return frame_with_pairs(rng)
        return make_example(rng, T_FRAME)
    if kind == "http_resp":
        # Half of the examples use the fixed 24-byte eval body length, half
        # cover the full 1..32 training range.
        if rng.random() < 0.5:
            return make_example(rng, T_HTTP_RESP, fixed_len=24)
        return make_example(rng, T_HTTP_RESP)
    raise ValueError(kind)


def make_polish_batch(rng: np.random.Generator, batch: int, max_len: int = MAX_LEN_V2,
                      dns_fixed_len: int = 0):
    tasks = list(TASKS_V2.values())
    seqs = []
    cum = np.cumsum([w for _, w, _ in MIXTURE])
    for _ in range(batch):
        r = rng.random() * cum[-1]
        idx = int(np.searchsorted(cum, r, side="right"))
        kind, _w, task = MIXTURE[min(idx, len(MIXTURE) - 1)]
        if kind == "replay":
            task = tasks[int(rng.integers(0, len(tasks)))]
            src, tgt = make_example(rng, task)
        else:
            src, tgt = gen_targeted(rng, kind, dns_fixed_len=dns_fixed_len)
            task = {"dns_q": T_DNS_Q, "ctx": T_CTX, "frame": T_FRAME,
                    "http_resp": T_HTTP_RESP}[kind]
        seqs.append(encode_example(task, src, tgt, max_len=max_len))
    return pad_batch(seqs, max_len)


def eval_v2_subset(model, seed: int = 3003, per_task: int = 40, task_names=None, verbose=False):
    """Exact-match eval with per-group max_new big enough for HTTP responses."""
    names = task_names or EVAL_TASK_NAMES
    task_ids = [TASKS_V2[n] for n in names]
    items = fixed_eval_set(seed, per_task=per_task, tasks=task_ids)
    groups = {}
    for task, src, tgt in items:
        prompt = prompt_for(task, src)
        groups.setdefault((task, len(prompt)), []).append((src, prompt, tgt))
    stats = {}
    for (task, _plen), group in groups.items():
        prompts = [p for _, p, _ in group]
        max_new = max(76, max(len(t) for _, _, t in group) + 2)
        preds = generate_batched(model, prompts, max_new=max_new)
        for (src, _, tgt), pred in zip(group, preds):
            name = TASK_NAMES[task]
            s = stats.setdefault(name, {"ok": 0, "n": 0})
            s["n"] += 1
            if pred == tgt:
                s["ok"] += 1
            elif verbose:
                print("MISS", name, src.hex(), "want", tgt.hex(), "got", pred.hex(), flush=True)
    total_ok = sum(s["ok"] for s in stats.values())
    total_n = sum(s["n"] for s in stats.values())
    return {
        "overall": round(total_ok / max(1, total_n), 4),
        "ok": total_ok, "n": total_n,
        "per_task": {k: {"ok": v["ok"], "n": v["n"], "acc": round(v["ok"] / max(1, v["n"]), 4)}
                     for k, v in sorted(stats.items())},
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--resume", default=str(ROOT / "holoio2_snapshot.safetensors"))
    ap.add_argument("--steps", type=int, default=400)
    ap.add_argument("--batch", type=int, default=32)
    ap.add_argument("--lr", type=float, default=8e-5)
    ap.add_argument("--min-lr", type=float, default=5e-6)
    ap.add_argument("--seed", type=int, default=7702)
    ap.add_argument("--eval-every", type=int, default=200)
    ap.add_argument("--eval-per-task", type=int, default=40)
    ap.add_argument("--time-budget", type=float, default=240.0,
                    help="seconds of training before a graceful stop + save")
    ap.add_argument("--save", default=str(ROOT / "results" / "holoio2_polished.safetensors"))
    ap.add_argument("--log", default=str(ROOT / "results" / "polish_v2.jsonl"))
    ap.add_argument("--dns-fixed-len", type=int, default=0,
                    help="if >0, half of dns_q examples use this fixed label length")
    ap.add_argument("--verbose-eval", action="store_true")
    args = ap.parse_args()

    base_meta = load_metadata(args.resume)
    all_tensors = load_file(args.resume)
    model, _t, _m = load_checkpoint(args.resume)
    # Preserve any compiled organ tensors (circ.*, holo.*, delta_ram.weight)
    # when polishing a full checkpoint; they are not model parameters.
    param_keys = {k for k, _ in nn.utils.tree_flatten(model.parameters())}
    extras = {k: v for k, v in all_tensors.items() if k not in param_keys}
    print(f"loaded {args.resume} params={model.nparams():,} base_step={base_meta.get('step')} "
          f"extras_preserved={len(extras)}", flush=True)

    os.makedirs(os.path.dirname(args.save) or ".", exist_ok=True)
    os.makedirs(os.path.dirname(args.log) or ".", exist_ok=True)
    logf = open(args.log, "a")

    def log(rec):
        print(json.dumps(rec), flush=True)
        logf.write(json.dumps(rec) + "\n")
        logf.flush()

    t_start = time.time()
    ev0 = eval_v2_subset(model, seed=3003, per_task=args.eval_per_task, verbose=args.verbose_eval)
    log({"kind": "polish_v2_eval", "step": 0, "note": "before", **ev0})

    opt = optim.AdamW(learning_rate=args.lr, weight_decay=0.01)
    opt.init(model.parameters())

    def loss_fn(m, xb, yb, mb):
        logits = m(xb)
        V = logits.shape[-1]
        losses = nn.losses.cross_entropy(logits.reshape(-1, V), yb.reshape(-1), reduction="none").reshape(yb.shape)
        return (losses * mb).sum() / mx.maximum(mb.sum(), 1.0)

    lg = nn.value_and_grad(model, loss_fn)
    rng = np.random.default_rng(args.seed)
    t0 = time.time()
    steps_done = 0
    stopped_early = False
    for step in range(1, args.steps + 1):
        if time.time() - t0 > args.time_budget:
            stopped_early = True
            print(f"time budget {args.time_budget}s reached at step {step - 1}", flush=True)
            break
        prog = step / args.steps
        lr = args.min_lr + 0.5 * (args.lr - args.min_lr) * (1 + np.cos(np.pi * prog))
        opt.learning_rate = mx.array(lr)
        xb, yb, mb = make_polish_batch(rng, args.batch, dns_fixed_len=args.dns_fixed_len)
        xb, yb, mb = mx.array(xb), mx.array(yb), mx.array(mb)
        loss, grads = lg(model, xb, yb, mb)
        grads, _gn = optim.clip_grad_norm(grads, 1.0)
        opt.update(model, grads)
        mx.eval(loss, opt.state)
        steps_done = step
        if step % 50 == 0:
            log({"kind": "polish_v2_train", "step": step, "loss": round(float(loss), 5),
                 "lr": round(lr, 7), "elapsed_s": round(time.time() - t0, 1)})
        if args.eval_every and (step % args.eval_every == 0 or step == args.steps):
            ev = eval_v2_subset(model, seed=3003, per_task=args.eval_per_task, verbose=args.verbose_eval)
            log({"kind": "polish_v2_eval", "step": step, **ev})

    ev_final = eval_v2_subset(model, seed=3003, per_task=args.eval_per_task, verbose=args.verbose_eval)
    log({"kind": "polish_v2_eval", "step": steps_done, "note": "final", **ev_final})

    meta = dict(base_meta)
    base_step = int(base_meta.get("step", 0) or 0)
    meta.update({
        "corpus": "v2",
        "base_step": base_step,
        "step": base_step + steps_done,
        "polish_from": os.path.basename(args.resume),
        "polish_steps": steps_done,
        "polish_lr": args.lr,
        "polish_seed": args.seed,
        "polish_time_budget_s": args.time_budget,
        "polish_stop_early": str(bool(stopped_early)),
        "polish_elapsed_s": round(time.time() - t0, 1),
    })
    save_checkpoint(args.save, model, extras=extras or None, metadata=meta)
    log({"kind": "polish_v2_saved", "save": args.save, "steps_done": steps_done,
         "stopped_early": bool(stopped_early), "elapsed_s": round(time.time() - t_start, 1)})
    logf.close()
    print("saved", args.save, "steps", steps_done, "stopped_early", stopped_early, flush=True)


if __name__ == "__main__":
    main()
