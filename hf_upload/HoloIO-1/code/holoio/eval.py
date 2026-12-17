"""Full held-out evaluation + organ ablations for a packed HOLOIO checkpoint.

Writes JSON evidence to results/eval.json and prints a human summary.
"""
from __future__ import annotations

import argparse
import json
import os
import struct
import time
import numpy as np
import mlx.core as mx

from .vocab import TASK_NAMES, TASKS, TASKS_V2, CORPORA, VOCAB_SIZE, SEP, EOS
from .corpus import fixed_eval_set, prompt_for, make_example, encode_example, pad_batch, MAX_LEN, MAX_LEN_V2
from .model import load_checkpoint
from .train import generate_batched
from .circuits import CircuitBank, sha256, tor_v3_identity, internet_checksum
from .runtime import HoloIO
from .hologram import HoloCodec, HoloStore
from .deltaram import DeltaRAM


def eval_exact_full(model, seed=3003, per_task=40, verbose_misses=3, tasks=None):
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
        preds = generate_batched(model, prompts, max_new=max_new)
        for (src, _, tgt), pred in zip(group, preds):
            name = TASK_NAMES[task]
            s = stats.setdefault(name, {"ok": 0, "n": 0})
            s["n"] += 1
            if pred == tgt:
                s["ok"] += 1
            elif len(misses) < verbose_misses * 10:
                misses.append({"task": name, "src": src.hex(), "want": tgt.hex(), "got": pred.hex()})
    total_ok = sum(s["ok"] for s in stats.values())
    total_n = sum(s["n"] for s in stats.values())
    return {
        "overall": round(total_ok / max(1, total_n), 4),
        "ok": total_ok, "n": total_n,
        "per_task": {k: {"ok": v["ok"], "n": v["n"], "acc": round(v["ok"] / max(1, v["n"]), 4)}
                     for k, v in sorted(stats.items())},
        "sample_misses": misses,
    }


def eval_byte_loss(model, seed=4004, n_per_task=30, tasks=None, max_len=MAX_LEN):
    rng = np.random.default_rng(seed)
    tasks = list(tasks) if tasks is not None else list(TASKS.values())
    seqs = []
    for task in tasks:
        for _ in range(n_per_task):
            src, tgt = make_example(rng, task)
            seqs.append(encode_example(task, src, tgt, max_len=max_len))
    x, y, m = pad_batch(seqs, max_len)
    logits = model(mx.array(x))
    mx.eval(logits)
    # chunked manual target-only cross entropy / top-1 accuracy
    import mlx.nn as nn
    losses = nn.losses.cross_entropy(logits.reshape(-1, VOCAB_SIZE), mx.array(y).reshape(-1), reduction="none").reshape(y.shape)
    mx.eval(losses)
    l = np.array(losses)
    wt = m.sum()
    tok_loss = float((l * m).sum() / wt)
    preds = np.array(mx.argmax(logits, axis=-1))
    tok_acc = float(((preds == y) * m).sum() / wt)
    return {"target_tokens": int(wt), "target_loss_nats": round(tok_loss, 5),
            "target_perplexity": round(float(np.exp(tok_loss)), 5),
            "target_token_accuracy": round(tok_acc, 5)}


def run_ablations(rt: HoloIO):
    out = {}
    # 1. Hash circuit ablation: zero the SHA-256 K tensor loaded in CircuitBank -> digest changes
    cb = rt.cb
    if cb is None:
        out["circuit_ablations"] = {"skipped": "checkpoint has no circ.* tensors"}
        key, val = 7, b"in-weight-secret-0000-0000000000"
        rt.ram.write(key, val)
        before = rt.ram.read(key)
        saved_M = rt.ram.M.copy()
        rt.ram.M[:] = 0.0
        after = rt.ram.read(key)
        rt.ram.M = saved_M
        out["delta_ram_ablation"] = {
            "key": key, "value_hex": val.hex(), "read_before": before.hex(),
            "read_when_weights_zeroed": after.hex(), "value_matches": before == val,
            "ablation_zeroes_read": after == b"\x00" * rt.ram.width,
        }
        return out
    msg = b"holoio-in-weight-circuit-ablation"
    good = sha256(cb, msg).hex()
    saved_k = list(cb.sha256_k)
    cb.sha256_k = [0] * len(saved_k)
    bad = sha256(cb, msg).hex()
    cb.sha256_k = saved_k
    out["sha256_circuit_ablation"] = {
        "good": good[:32] + "...", "corrupted": bad[:32] + "...",
        "changed": good != bad, "restored_matches": sha256(cb, msg).hex() == good,
    }
    # 2. DeltaRAM ablation: zero the RAM matrix -> reads become zero (causal dependence)
    key, val = 7, b"in-weight-secret-0000-0000000000"
    rt.ram.write(key, val)
    before = rt.ram.read(key)
    saved_M = rt.ram.M.copy()
    rt.ram.M[:] = 0.0
    after = rt.ram.read(key)
    rt.ram.M = saved_M
    out["delta_ram_ablation"] = {
        "key": key, "value_hex": val.hex(), "read_before": before.hex(),
        "read_when_weights_zeroed": after.hex(), "value_matches": before == val,
        "ablation_zeroes_read": after == b"\x00" * rt.ram.width,
    }
    # 3. Ed25519 params ablation: Tor v3 hostname changes when curve constants are broken
    seed = bytes(range(32))
    h_good = tor_v3_identity(cb, seed)["hostname"].decode()
    saved_p = cb.ed_p
    cb.ed_p = saved_p - 2
    try:
        h_bad = tor_v3_identity(cb, seed)["hostname"].decode()
    except Exception as e:  # noqa: BLE001
        h_bad = f"error:{type(e).__name__}"
    cb.ed_p = saved_p
    out["tor_circuit_ablation"] = {
        "good": h_good, "corrupted": h_bad, "changed": h_good != h_bad,
        "restored": tor_v3_identity(cb, seed)["hostname"].decode() == h_good,
    }
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--checkpoint", required=True)
    ap.add_argument("--out", default="results/eval.json")
    ap.add_argument("--per-task", type=int, default=40)
    ap.add_argument("--corpus", choices=["v1", "v2"], default="v1")
    ap.add_argument("--seed", type=int, default=3003, help="held-out test seed (use fresh seed for polished models)")
    args = ap.parse_args()
    max_len = MAX_LEN_V2 if args.corpus == "v2" else MAX_LEN
    tasks = list(CORPORA[args.corpus].values())
    t0 = time.time()
    rt = HoloIO(args.checkpoint)
    model = rt.model
    res = {"checkpoint": args.checkpoint, "meta": dict(rt.meta), "params": model.nparams()}
    res["heldout_exact"] = eval_exact_full(model, seed=args.seed, per_task=args.per_task, tasks=tasks)
    res["heldout_byte_loss"] = eval_byte_loss(model, seed=args.seed + 1001, n_per_task=30, tasks=tasks, max_len=max_len)
    res["heldout_seed"] = args.seed
    res["ablations"] = run_ablations(rt)
    res["elapsed_s"] = round(time.time() - t0, 1)
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w") as f:
        json.dump(res, f, indent=2)
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
