#!/usr/bin/env python3
"""First HoloIO-1 bench cycle on chi-1: 11 protocol families + lm-eval smoke row, signed cairns, summary JSON."""
from __future__ import annotations
import hashlib, json, os, pathlib, sys, time, urllib.request, urllib.error, statistics
ROOT = pathlib.Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT))
from holoio.corpus import fixed_eval_set
from holoio.vocab import CORPORA, TASK_NAMES
from swarm.holo_cairn import sign_cairn, cairn_hash, merkle_root
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

BASE = os.environ.get("HOLOIO_ENDPOINT", "https://rpc.holosol.xyz")
OUT = os.environ.get("BENCH_OUT", "/mnt/holosol/holoio_bench_cycle.json")
ITEMS_OUT = os.environ.get("BENCH_ITEMS_OUT", "/mnt/holosol/holoio_bench_items.jsonl")
SEED = int(os.environ.get("BENCH_SEED", "8601"))
CHI1_HOURLY_EUR = 0.2958  # half of live_server_hourly_eur 0.5916 for lt-1+chi-1; chi-1 machine share
PER_TASK = int(os.environ.get("BENCH_PER_TASK", "40"))
KEY = Ed25519PrivateKey.from_private_bytes(hashlib.sha256(b"holoio-bench-cycle-key-v1").digest())

def q(path):
    return urllib.request.Request(BASE + path, headers={"User-Agent": "holoio-bench/1"})

def eurusd():
    try:
        d = json.load(urllib.request.urlopen("https://api.frankfurter.app/latest?from=EUR&to=USD", timeout=10))
        return float(d["rates"]["USD"]), d.get("date")
    except Exception as e:
        return 1.0704, "fallback-2026-12-16"

def cost_fields(elapsed_s, n, passed, rate):
    row_cost = elapsed_s / 3600.0 * CHI1_HOURLY_EUR * rate
    return {"usd_per_item": round(row_cost / max(1, n), 8), "usd_per_correct": (round(row_cost / passed, 8) if passed else None),
            "row_cost_usd": round(row_cost, 8), "machine_hourly_eur": CHI1_HOURLY_EUR, "eurusd": rate,
            "cost_basis": "chi-1 wall-clock machine hours x Cherry price share x EURUSD; includes harness box; endpoint serving box in live server reserve"}

def run_item(task, src_hex, timeout=20):
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(q(f"/holoio/v1/run?task={task}&src={src_hex}"), timeout=timeout) as r:
            body = json.loads(r.read()); hdr = bool(r.headers.get("X-Holo-Receipt")); status = r.status
        return {"status": status, "body": body, "receipt": hdr, "latency_ms": round((time.perf_counter() - t0) * 1000, 2), "error": None}
    except urllib.error.HTTPError as e:
        return {"status": e.code, "body": None, "receipt": False, "latency_ms": round((time.perf_counter() - t0) * 1000, 2), "error": f"HTTP {e.code}"}
    except Exception as e:
        return {"status": 0, "body": None, "receipt": False, "latency_ms": round((time.perf_counter() - t0) * 1000, 2), "error": type(e).__name__ + ": " + str(e)[:120]}

def sign_result(task, src_hex, res, ok):
    obj = {"kind": "result", "task": f"bench:{task}", "prev": "0" * 64, "slot": int(time.time()),
           "body": hashlib.sha256((src_hex + "|" + json.dumps(res, sort_keys=True)).encode()).hexdigest(), "lease": 0}
    c = sign_cairn(obj, KEY)
    return cairn_hash(c)

def pct(vals, p):
    if not vals: return 0.0
    s = sorted(vals); k = min(len(s) - 1, max(0, int(round((len(s) - 1) * p))))
    return round(s[k], 2)

def main():
    fx, fxdate = eurusd(); t_cycle = time.time(); items = []; rows = {}; calls = 0; ok_total = 0; n_total = 0
    tasks = list(CORPORA["v2"].values())
    per_task = {}
    for task in tasks:
        name = TASK_NAMES[task]; res = fixed_eval_set(SEED, per_task=PER_TASK, tasks=[task])
        ok = 0; lats = []; tok_in = 0; tok_out = 0; hashes = []; row_t0 = time.perf_counter()
        for t, src, tgt in res:
            src_hex = src.hex(); rr = run_item(name, src_hex); calls += 1
            got = None
            if rr["body"] and isinstance(rr["body"], dict): got = rr["body"].get("output_hex")
            good = bool(got == tgt.hex() and rr["receipt"]); ok += int(good); lats.append(rr["latency_ms"]); tok_in += len(src); tok_out += len(tgt)
            h = sign_result(name, src_hex, {"status": rr["status"], "ok": good, "output_match": got == tgt.hex(), "receipt": rr["receipt"]}, good); hashes.append(h)
            items.append({"family": "protocol", "suite": name, "id": f"{name}:{len(items)}", "ok": good, "latency_ms": rr["latency_ms"], "cairn": h})
        n = len(res); row_elapsed = time.perf_counter() - row_t0; ok_total += ok; n_total += n; cf = cost_fields(row_elapsed, n, ok, fx)
        row = {"suite": name, "category": "HoloIO protocol families", "score": round(ok / max(1, n), 4), "passed": ok, "items": n,
               "tokens_in_per_item": round(tok_in / max(1, n), 2), "tokens_out_per_item": round(tok_out / max(1, n), 2),
               "time_p50_ms": pct(lats, .50), "time_p95_ms": pct(lats, .95), "row_elapsed_s": round(row_elapsed, 3),
               "time_basis": "end-to-end wall-clock at caller (chi-1) to public URL, including DNS/TLS/HTTP",
               "harness": "HoloIO protocol exact-eval (byte compare)", "harness_commit": "local", "harness_settings": f"seed {SEED}, {PER_TASK} per task",
               "other_side": "unmatched", "other_side_note": "no published frontier protocol score", "partial": False,
               "signed_item_cairns": len(hashes), "cairn_root": merkle_root(hashes), **cf}
        rows[name] = row; per_task[name] = {"ok": ok, "n": n}
    # lm-eval smoke row (only for suites whose harness is lm-eval; frontier side unmatched because no cited lm-eval frontier number verified)
    lm_row = None; lm_err = None
    try:
        from lm_eval.api.model import LM
        from lm_eval import simple_evaluate
        class HoloIO1LM(LM):
            def __init__(self):
                super().__init__(); self.calls = 0; self.lats = []; self.tin = 0; self.tout = 0; self.errors = 0
            @property
            def rank(self): return 0
            @property
            def world_size(self): return 1
            def _call(self, text):
                data = text.encode("utf-8", "ignore")[:64]; r = run_item("echo", data.hex(), 15); self.calls += 1; self.lats.append(r["latency_ms"]); self.tin += len(data)
                if r["status"] != 200: self.errors += 1; return ""
                out = bytes.fromhex(r["body"].get("output_hex", "")); self.tout += len(out)
                return out.decode("utf-8", "ignore")
            def loglikelihood(self, requests):
                out = []
                for req in requests:
                    ctx, cont = req.args; self._call(ctx + cont); out.append((0.0, False))
                return out
            def loglikelihood_rolling(self, requests):
                out = []
                for req in requests: self._call(req.args[0]); out.append(0.0)
                return out
            def generate_until(self, requests):
                return [self._call(req.args[0])[:200] for req in requests]
        lm = HoloIO1LM(); t0 = time.time()
        res = simple_evaluate(model=lm, tasks=["gsm8k"], limit=10, bootstrap_iters=0)
        score = None
        try:
            rr = res["results"]["gsm8k"]
            vals = [v for k, v in rr.items() if isinstance(v, (int, float)) and ("exact" in k or "acc" in k)]
            score = float(vals[0]) if vals else None
        except Exception:
            score = None
        lm_elapsed = time.time() - t0; lm_cf = cost_fields(lm_elapsed, 10, 0, fx)
        lm_row = {"suite": "gsm8k", "category": "Math (lm-eval smoke; partial)", "score": score, "items": 10, "passed": None,
                  "tokens_in_per_item": round(lm.tin / max(1, lm.calls), 2), "tokens_out_per_item": round(lm.tout / max(1, lm.calls), 2),
                  "time_p50_ms": pct(lm.lats, .50), "time_p95_ms": pct(lm.lats, .95), "row_elapsed_s": round(lm_elapsed, 3),
                  "time_basis": "end-to-end wall-clock at caller (chi-1) to public URL, including DNS/TLS/HTTP",
                  "harness": "lm-evaluation-harness 0.4.13", "harness_commit": "pip lm-eval==0.4.13", "harness_settings": "gsm8k, limit 10, generation output from endpoint echo task",
                  "other_side": "unmatched", "other_side_note": "cited frontier gsm8k number harness not confirmed lm-eval; row unmatched", "partial": True,
                  "endpoint_calls": lm.calls, "endpoint_errors": lm.errors, "elapsed_s": round(lm_elapsed, 1), **lm_cf}
        rows["gsm8k_lm_eval_smoke"] = lm_row
    except Exception as e:
        lm_err = type(e).__name__ + ": " + str(e)[:300]
    cycle = {"schema": "holoio/bench_cycle/1", "status": "finished", "cycle_id": time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()),
             "started_unix": int(t_cycle), "finished_unix": int(time.time()), "elapsed_s": round(time.time() - t_cycle, 1),
             "model": "HoloIO-1", "model_sha": "4cad764072a70523573cc0e312b7be039fb86ebbe98624ae59b049de2b5f5b9f",
             "endpoint": BASE, "harness_box": "holosol-chi-1", "seed": SEED, "per_task": PER_TASK, "measurement": {"time": "end-to-end at caller over public URL", "fx_rate": fx, "fx_date": fxdate, "chi1_hourly_eur": CHI1_HOURLY_EUR},
             "self_run": True, "canonical": False, "not_a_win": True,
             "summary": {"protocol_ok": ok_total, "protocol_n": n_total, "protocol_score": round(ok_total / max(1, n_total), 4), "endpoint_calls": calls + (lm_row or {}).get("endpoint_calls", 0)},
             "rows": rows, "lm_eval_error": lm_err,
             "caveats": ["First cycle proves the loop, cairns, cost/token/time columns and endpoint. HoloIO-1 is a 5.25M byte-native protocol model; on general suites it scores near chance.",
                         "lm-eval row is a partial smoke (gsm8k limit 10) and its other side is unmatched; official per-suite harnesses for non-lm-eval rows are still pending.",
                         "Cost per item includes chi-1 machine hours at Cherry price share 0.2958 EUR/hr x EURUSD; never 0.0."],
             "bench_index": "docs/bench_index.json"}
    # write items jsonl first
    p = pathlib.Path(ITEMS_OUT); p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w") as f:
        for it in items: f.write(json.dumps(it) + "\n")
    cycle["item_cairns_root_all"] = merkle_root([it["cairn"] for it in items])
    outp = pathlib.Path(OUT); outp.parent.mkdir(parents=True, exist_ok=True)
    tmp = str(outp) + ".tmp"; pathlib.Path(tmp).write_text(json.dumps(cycle, indent=2) + "\n"); os.replace(tmp, outp)
    print(json.dumps({"ok": True, "out": str(outp), "protocol": cycle["summary"], "lm_eval_row": lm_row, "lm_eval_error": lm_err}, indent=1)[:1600])

if __name__ == "__main__": main()
