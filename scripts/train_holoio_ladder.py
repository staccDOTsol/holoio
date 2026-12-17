#!/usr/bin/env python3
"""Generic HoloIO ladder trainer (HoloIO-3 v4 / HoloIO-4+) with held-out-clean fresh data every step.

Same clean EvalOverlapFilter + v2 protocol corpus as HoloIO-3 v4. Supports
multiprocess batch prefetch (--workers) so CPU data generation does not starve
the GPU during the speedrun. Each step's batch is deterministic from
(seed + step*1000003), so parallel generation is byte-identical to inline.
"""
from __future__ import annotations
import argparse, json, os, pathlib, sys, time
from collections import deque
from concurrent.futures import ProcessPoolExecutor
import multiprocessing as mp

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import numpy as np

from holoio.eval_filter import EvalOverlapFilter, example_hash, DEFAULT_EVAL_SEEDS
from holoio.corpus import make_example, encode_example, pad_batch, MAX_LEN_V2
from holoio.vocab import (
    T_CTX, T_DNS_Q, T_ACK, T_BT_EXT, T_BT_HS, T_BT_MSG, T_ECHO, T_FRAME,
    T_HTTP_REQ, T_HTTP_RESP, T_TRACKER,
)

MIX = [
    (T_CTX, 0.26), (T_DNS_Q, 0.26), (T_FRAME, 0.08), (T_ECHO, 0.06),
    (T_BT_MSG, 0.07), (T_HTTP_REQ, 0.06), (T_HTTP_RESP, 0.06),
    (T_TRACKER, 0.05), (T_ACK, 0.04), (T_BT_EXT, 0.03), (T_BT_HS, 0.03),
]
MIX_LABEL = "ctx26 dns26 frame8 bt_msg7 http_req6 http_resp6 echo6 tracker5 ack4 bt_ext3 bt_hs3"
_WORKER = {}


def _init_worker(eval_seeds):
    _WORKER["flt"] = EvalOverlapFilter(seeds=eval_seeds)
    _WORKER["tasks"] = [t for t, _ in MIX]
    p = np.array([x for _, x in MIX], dtype=np.float64)
    _WORKER["probs"] = p / p.sum()


def _gen_batch(step, seed, batch, max_len):
    flt = _WORKER["flt"]
    tasks = _WORKER["tasks"]
    probs = _WORKER["probs"]
    rng = np.random.default_rng(seed)
    seqs = []
    hashes = []
    rejected = 0
    tries = 0
    while len(seqs) < batch and tries < batch * 200:
        tries += 1
        t = int(rng.choice(tasks, p=probs))
        src, tgt = make_example(rng, t)
        if not flt.is_clean(t, src, tgt):
            rejected += 1
            continue
        seqs.append(encode_example(t, src, tgt, max_len=max_len))
        hashes.append(example_hash(t, src, tgt))
    if len(seqs) < batch:
        raise RuntimeError(f"eval filter could not fill batch at step {step}")
    xb, yb, mb = pad_batch(seqs, max_len)
    return xb, yb, mb, rejected, hashes


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rung", default="holoio-4")
    ap.add_argument("--config", default=str(ROOT / "configs" / "holoio4.json"))
    ap.add_argument("--steps", type=int, default=20000)
    ap.add_argument("--batch", type=int, default=32)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--seed", type=int, default=9201)
    ap.add_argument("--device", default="cuda")
    ap.add_argument("--save", default=str(ROOT / "results" / "holoio4.safetensors"))
    ap.add_argument("--log", default=str(ROOT / "results" / "holoio4_train.jsonl"))
    ap.add_argument("--save-every", type=int, default=500)
    ap.add_argument("--workers", type=int, default=0, help="prefetch worker processes; 0/1 = inline")
    ap.add_argument("--eval-seeds", default=os.environ.get("HOLOIO_EVAL_SEEDS", ",".join(str(x) for x in DEFAULT_EVAL_SEEDS)))
    ap.add_argument("--baseline", default="HoloIO-3 v4 result pending on same seed 9109")
    ap.add_argument("--eval-seed-required", default="9109")
    a = ap.parse_args()
    cfgdoc = json.load(open(a.config))
    cfg = cfgdoc["config"]
    eval_seeds = [int(x) for x in a.eval_seeds.split(",") if x.strip()]
    max_len = max(int(cfg.get("max_len", MAX_LEN_V2)), MAX_LEN_V2)

    pool = None
    rejected = 0
    if a.workers and a.workers > 1:
        ctx = mp.get_context("spawn")
        pool = ProcessPoolExecutor(max_workers=a.workers, mp_context=ctx, initializer=_init_worker, initargs=(tuple(eval_seeds),))
        print(json.dumps({"phase": "prefetch_pool", "workers": a.workers}), flush=True)
    else:
        flt = EvalOverlapFilter(seeds=eval_seeds)
        tasks = [t for t, _ in MIX]
        probs = np.array([p for _, p in MIX], dtype=np.float64)
        probs /= probs.sum()
        rejected = 0
        print(json.dumps({"phase": "eval_filter", **flt.summary()}), flush=True)

    import torch
    from holoio.torch_model import TorchByteLlama
    from holoio.st import save_file
    device = torch.device(a.device)
    model = TorchByteLlama(cfg).to(device)
    nparams = sum(p.numel() for p in model.parameters())
    opt = torch.optim.AdamW(model.parameters(), lr=a.lr, weight_decay=0.01, foreach=False)
    print(json.dumps({"phase": "train_start", "rung": a.rung, "params": nparams, "expected_params": cfgdoc.get("expected_params"), "steps": a.steps, "batch": a.batch, "lr": a.lr, "seed": a.seed, "device": a.device, "eval_seeds": eval_seeds, "save": a.save}), flush=True)
    os.makedirs(os.path.dirname(a.log) or ".", exist_ok=True)
    os.makedirs(os.path.dirname(a.save) or ".", exist_ok=True)
    logf = open(a.log, "a")
    t0 = time.time()
    seen = set()

    def inline_batch(step):
        nonlocal rejected
        rng = np.random.default_rng(a.seed + step * 1000003)
        seqs = []
        hashes = []
        tries = 0
        while len(seqs) < a.batch and tries < a.batch * 200:
            tries += 1
            t = int(rng.choice(tasks, p=probs))
            src, tgt = make_example(rng, t)
            if not flt.is_clean(t, src, tgt):
                rejected += 1
                continue
            seqs.append(encode_example(t, src, tgt, max_len=max_len))
            hashes.append(example_hash(t, src, tgt))
        if len(seqs) < a.batch:
            raise RuntimeError("eval filter could not fill batch")
        xb, yb, mb = pad_batch(seqs, max_len)
        return xb, yb, mb, 0, hashes

    pending = deque()
    next_step = 1

    def fill():
        nonlocal next_step
        if pool is None:
            return
        while len(pending) < a.workers * 2 and next_step <= a.steps:
            pending.append((next_step, pool.submit(_gen_batch, next_step, a.seed + next_step * 1000003, a.batch, max_len)))
            next_step += 1

    fill()
    try:
        for step in range(1, a.steps + 1):
            if pool is not None:
                fut_step, fut = pending.popleft()
                fill()
                xb, yb, mb, rej, hashes = fut.result()
                rejected += rej
                assert fut_step == step
            else:
                xb, yb, mb, _, hashes = inline_batch(step)
            seen.update(hashes)
            x = torch.from_numpy(xb.astype(np.int64)).to(device)
            y = torch.from_numpy(yb.astype(np.int64)).to(device)
            m = torch.from_numpy(mb.astype(np.float32)).to(device)
            logits = model(x)
            loss = (torch.nn.functional.cross_entropy(logits.reshape(-1, logits.shape[-1]), y.reshape(-1), reduction="none").reshape(y.shape) * m).sum() / m.sum().clamp(min=1.0)
            opt.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step()
            if step % 10 == 0 or step == a.steps:
                rec = {
                    "step": step, "loss": round(float(loss.item()), 5),
                    "elapsed_s": round(time.time() - t0, 1), "unique_examples": len(seen),
                    "filtered_rejected": rejected, "mix": MIX_LABEL,
                    "rung": a.rung, "workers": a.workers,
                }
                print(json.dumps(rec), flush=True)
                logf.write(json.dumps(rec) + "\n")
                logf.flush()
            if step % a.save_every == 0 or step == a.steps:
                sd = {k: v.detach().cpu().float().numpy() for k, v in model.state_dict().items()}
                meta = {
                    "rung": a.rung, "redesign": "fresh-data-harder-mix-v3-prefetch",
                    "config": json.dumps(cfg), "format": "holoio-1", "step": str(step),
                    "data_seed": str(a.seed), "params": str(nparams), "corpus": "v2",
                    "eval_seed_required": str(a.eval_seed_required),
                    "eval_seeds_filtered": ",".join(str(x) for x in eval_seeds),
                    "overlap_scope": "variable bytes strict 13-gram clean; fixed protocol template constants exempt for byte-exact coverage",
                    "baseline": a.baseline,
                }
                save_file(sd, a.save + ".tmp", metadata=meta)
                os.replace(a.save + ".tmp", a.save)
    finally:
        if pool is not None:
            pool.shutdown(wait=False, cancel_futures=True)
    print(json.dumps({"phase": "train_done", "rung": a.rung, "step": a.steps, "elapsed_s": round(time.time() - t0, 1), "params": nparams, "save": a.save}), flush=True)


if __name__ == "__main__":
    main()
