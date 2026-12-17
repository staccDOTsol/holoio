#!/usr/bin/env python3
"""Dedicated lm-eval bench runner for chi-1 / lt-1.

Claims lm-evaluation-harness suites from the shared leased queue on lt-1,
evaluates real HoloIO-1 byte-model loglikelihood / generate responses per doc
using lm-eval task prompts, filters and process_results, and publishes each
item result immediately via signed bench_state publish.
"""
from __future__ import annotations
import argparse, json, math, os, pathlib, shlex, socket, subprocess, sys, time
from collections import defaultdict
ROOT = pathlib.Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT))
BOX = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith('-') else ("lt-1" if socket.gethostname().startswith("holosol-lt") else "chi-1")
STATE_LOCAL = BOX == "lt-1"
SSH = ["ssh","-i","/root/.ssh/bench_lt1","-o","IdentitiesOnly=yes","-o","StrictHostKeyChecking=no","-o","ControlMaster=auto","-o","ControlPath=/tmp/bench_ctl","-o","ControlPersist=60","root@84.32.151.122"]
HOURLY_EUR = 0.2958; EURUSD = 1.0704
CHECKPOINT = os.environ.get("HOLOIO1_CHECKPOINT", "/opt/holoio-bench/models/HoloIO-1/model.safetensors")

TASK_MAP = {
    "gpqa_diamond": "gpqa_diamond_zeroshot",
    "musr": "leaderboard_musr",
    "ifeval": "ifeval",
    "math_500": None,
    "mgsm": "mgsm_direct",
    "truthfulqa": "truthfulqa_mc2",
    "arc_challenge": "arc_challenge",
    "winogrande": "winogrande",
    "gsm8k": "gsm8k",
    "piqa": "piqa",
    "bbh": "bbh",
    "mmlu_pro": "mmlu_pro",
    "hellaswag": "hellaswag",
    "supergpqa": None,
    "global_mmlu": "global_mmlu_full_en",
    "mmmlu": "mmmlu",
    "medqa": "medqa_4options",
    "legalbench": "legalbench",
    "ruler": "ruler",
    "longbench_v2": "longbench2",
}

def state_call(args, data=None):
    if STATE_LOCAL:
        cmd = ["python3", "/opt/bench/bench_state.py"] + args
    else:
        cmd = SSH + ["python3 /opt/bench/bench_state.py " + " ".join(shlex.quote(x) for x in args)]
    r = subprocess.run(cmd, input=(json.dumps(data).encode() if data is not None else None), capture_output=True)
    if r.returncode != 0:
        raise RuntimeError("state err: " + r.stderr.decode()[:300])
    out = r.stdout.decode().strip()
    try:
        return json.loads(out) if out else None
    except Exception:
        return out

def publish(it):
    return state_call(["publish"], it)

def flatten_tasks(obj):
    out = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, dict) and not hasattr(v, "build_all_requests"):
                out.update(flatten_tasks(v))
            elif hasattr(v, "build_all_requests"):
                out[getattr(v, "task_name", k)] = v
    return out

def iter_tasks(task_dict):
    return flatten_tasks(task_dict)

class HoloIOByteLM:
    def __init__(self, checkpoint=CHECKPOINT, threads=1):
        sys.path.insert(0, "/opt/holoio-bench")
        import numpy as np
        from holoio.st import load_file, load_metadata
        from holoio.model_np import NumpyByteLlama
        from holoio.vocab import DEFAULT_CFG, BOS, EOS
        self.np = np; self.BOS = BOS; self.EOS = EOS
        tensors = load_file(checkpoint); meta = load_metadata(checkpoint)
        cfg = json.loads(meta.get("config", "{}")) if meta.get("config") else DEFAULT_CFG
        self.cfg = cfg; self.model = NumpyByteLlama(cfg, tensors)
        self.max_len = int(cfg.get("max_len", 128))

    def _logits(self, ids):
        arr = self.np.asarray(ids, dtype=self.np.int64)
        return self.model.forward(arr)

    def loglikelihood(self, ctx, cont):
        c = str(ctx).encode("utf-8"); t = str(cont).encode("utf-8")
        if not t:
            return (0.0, True)
        cap = self.max_len - 1
        if len(t) > cap: t = t[:cap]
        if len(c) > cap - len(t): c = c[-(cap - len(t)):]
        ids = [self.BOS] + list(c) + list(t)
        logits = self._logits(ids)
        rows = logits[len(c):len(c) + len(t)]
        mx = rows.max(axis=1, keepdims=True)
        ex = self.np.exp(rows - mx); lse = self.np.log(ex.sum(axis=1, keepdims=True))
        logp = rows - mx - lse
        targets = self.np.asarray(list(t), dtype=self.np.int64)
        total = float(logp[self.np.arange(len(t)), targets].sum())
        is_greedy = bool((rows.argmax(axis=1) == targets).all())
        return (total, is_greedy)

    def loglikelihood_rolling(self, text):
        t = str(text).encode("utf-8")
        if not t:
            return 0.0
        cap = self.max_len - 1
        if len(t) > cap: t = t[-cap:]
        ids = [self.BOS] + list(t)
        logits = self._logits(ids)
        rows = logits[:len(t)]
        mx = rows.max(axis=1, keepdims=True)
        ex = self.np.exp(rows - mx); lse = self.np.log(ex.sum(axis=1, keepdims=True))
        logp = rows - mx - lse
        targets = self.np.asarray(list(t), dtype=self.np.int64)
        return float(logp[self.np.arange(len(t)), targets].sum())

    def generate_until(self, ctx, gen_kwargs):
        gen_kwargs = gen_kwargs or {}
        max_new = int(gen_kwargs.get("max_gen_toks", 128))
        max_new = max(1, min(max_new, 256))
        c = str(ctx).encode("utf-8")
        cap = self.max_len - 1
        if len(c) > cap: c = c[-cap:]
        prompt = [self.BOS] + list(c)
        out = self.model.generate(prompt, max_new=max_new, eos=self.EOS)
        # model.generate returns bytes; may include control tokens converted with &0xff
        text = out.decode("utf-8", "ignore")
        untils = gen_kwargs.get("until") or []
        if isinstance(untils, str): untils = [untils]
        for u in untils:
            if u:
                i = text.find(str(u))
                if i >= 0: text = text[:i]
        return text

def score_item(task, doc, insts, lm):
    t0 = time.perf_counter(); tin = 0; tout = 0
    for ins in insts:
        rt = ins.request_type
        if rt == "loglikelihood":
            ctx, cont = ins.arguments
            tin += len(str(ctx).encode("utf-8")); tout += len(str(cont).encode("utf-8"))
            ins.resps = [lm.loglikelihood(ctx, cont)]
        elif rt == "loglikelihood_rolling":
            text = ins.arguments[0]
            tin += len(str(text).encode("utf-8"))
            ins.resps = [lm.loglikelihood_rolling(text)]
        elif rt == "generate_until":
            ctx, gen_kwargs = ins.arguments
            tin += len(str(ctx).encode("utf-8"))
            out = lm.generate_until(ctx, gen_kwargs)
            tout += len(out.encode("utf-8"))
            ins.resps = [out]
        elif rt == "multiple_choice":
            ctx, choices = ins.arguments
            lls = [lm.loglikelihood(ctx, ch)[0] for ch in choices]
            tin += len(str(ctx).encode("utf-8")); tout += sum(len(str(ch).encode("utf-8")) for ch in choices)
            ins.resps = [lls]
        else:
            raise RuntimeError(f"unsupported request_type {rt}")
    task._instances = insts
    task.apply_filters()
    fkeys = list(insts[0].filtered_resps.keys())
    metrics_by_filter = []
    for fk in fkeys:
        m = task.process_results(doc, [i.filtered_resps[fk] for i in insts])
        metrics_by_filter.append({k: float(v) for k, v in m.items() if isinstance(v, (int, float)) or hasattr(v, "__float__")})
    keys = set().union(*[set(m) for m in metrics_by_filter]) if metrics_by_filter else set()
    primary = next((k for k in ("acc_norm", "acc", "exact_match", "pass@1", "score") if k in keys), None)
    if primary is None:
        primary = sorted(keys)[0] if keys else None
    vals = [m[primary] for m in metrics_by_filter if primary in m] if primary else [0.0]
    best = max(vals) if vals else 0.0
    passed = bool(best >= 1.0) if primary and ("acc" in primary or "exact" in primary or "pass" in primary) else bool(best > 0.0)
    ms = max(0.001, (time.perf_counter() - t0) * 1000.0)
    return passed, ms, tin, tout, {primary: best} if primary else {}

def run_suite(suite, lm, limit=None, dry_run=False):
    from lm_eval.tasks import TaskManager
    task_name = TASK_MAP.get(suite)
    if not task_name:
        if not dry_run:
            state_call(["mark-harness-pending", suite])
        return 0
    tm = TaskManager()
    loaded = tm.load_task_or_group(task_name)
    tasks = iter_tasks(loaded)
    if not tasks:
        raise RuntimeError(f"no lm-eval tasks loaded for {task_name}")
    pub_idx = 0
    for tname, task in tasks.items():
        task.build_all_requests(limit=limit, rank=0, world_size=1)
        insts = sorted(task.instances, key=lambda x: (x.doc_id, x.idx))
        groups = defaultdict(list)
        for ins in insts: groups[ins.doc_id].append(ins)
        docs = list(task.doc_iterator(rank=0, limit=limit, world_size=1))
        for pos, (doc_id, doc) in enumerate(docs):
            dins = sorted(groups.get(doc_id, []), key=lambda x: x.idx)
            if not dins: continue
            passed, ms, tin, tout, metric = score_item(task, doc, dins, lm)
            usd = round(ms / 1000.0 / 3600.0 * HOURLY_EUR * EURUSD, 8)
            if dry_run:
                print(json.dumps({"dry_run": True, "suite": suite, "task": tname, "i": pub_idx, "doc_id": doc_id, "pass": passed, "ms": round(ms, 2), "metric": metric}), flush=True)
            else:
                rec = {"suite": suite, "i": pub_idx, "pass": passed, "ms": round(ms, 2), "usd": usd, "tokens_in": tin, "tokens_out": tout, "runner": BOX}
                publish(rec)
            pub_idx += 1
            if limit is not None and pub_idx >= limit: break
        if limit is not None and pub_idx >= limit: break
    if not dry_run:
        state_call(["finish-suite", suite, BOX])
    return pub_idx

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("box", nargs="?", default=BOX); ap.add_argument("--suite"); ap.add_argument("--limit", type=int, default=None); ap.add_argument("--dry-run", action="store_true"); ap.add_argument("--checkpoint", default=CHECKPOINT); ap.add_argument("--threads", type=int, default=1)
    args = ap.parse_args()
    if os.environ.get("OPENBLAS_NUM_THREADS") is None: os.environ["OPENBLAS_NUM_THREADS"] = str(args.threads)
    lm = HoloIOByteLM(args.checkpoint, args.threads) if not args.dry_run or args.suite else None
    if args.suite:
        n = run_suite(args.suite, lm, args.limit, args.dry_run)
        print(json.dumps({"suite": args.suite, "items": n, "dry_run": args.dry_run}), flush=True); return
    if not args.dry_run:
        state_call(["register", BOX, str(int(time.time()))])
    last_hb = time.time()
    while True:
        claimed = state_call(["claim", BOX, "lm_eval"])
        if not claimed or not claimed.get("suite"):
            if not args.dry_run and time.time() - last_hb > 5:
                state_call(["heartbeat", BOX]); last_hb = time.time()
            time.sleep(2); continue
        suite = claimed["suite"]; meta = claimed.get("meta", {})
        print(json.dumps({"runner": BOX, "suite": suite, "started": int(time.time()), "harness": meta.get("harness")}), flush=True)
        try:
            if lm is None: lm = HoloIOByteLM(args.checkpoint, args.threads)
            n = run_suite(suite, lm, args.limit, args.dry_run)
            print(json.dumps({"runner": BOX, "suite": suite, "published": n}), flush=True)
        except Exception as e:
            print(json.dumps({"runner": BOX, "suite": suite, "err": type(e).__name__ + ": " + str(e)[:300]}), flush=True)
            try: state_call(["mark-harness-pending", suite])
            except Exception: pass
        time.sleep(1)

if __name__ == "__main__":
    main()
