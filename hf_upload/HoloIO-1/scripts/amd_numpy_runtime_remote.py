"""Run the HOLOIO NumPy runtime on the AMD box for parity/benchmark comparisons.

Reads a JSON job from stdin, writes JSON to stdout. Stdlib + numpy only (the
AMD fullstacc-factory venv has numpy). Uses C:\\Users\\User\\holoio by default.

Job schema:
  {
    "repo": "C:\\Users\\User\\holoio",
    "checkpoint": "C:\\Users\\User\\holoio\\results\\holoio-1.safetensors",
    "warmup": 1,
    "cases": [
      {"name": "...", "task": 259, "src_hex": "6869", "max_new": 12, "repeats": 1}
    ]
  }
"""
import json
import os
import sys
import time


def main():
    job = json.loads(sys.stdin.read())
    repo = job.get("repo", r"C:\Users\User\holoio")
    ckpt = job.get("checkpoint", os.path.join(repo, "results", "holoio-1.safetensors"))
    sys.path.insert(0, repo)
    from holoio.runtime import HoloIO  # noqa: E402

    t0 = time.perf_counter()
    rt = HoloIO(ckpt, backend="numpy")
    load_s = time.perf_counter() - t0
    cases = job.get("cases", [])
    warmup = int(job.get("warmup", 1))
    if warmup > 0 and cases:
        c = cases[0]
        src = bytes.fromhex(c["src_hex"])
        for _ in range(warmup):
            rt.lm_generate(int(c["task"]), src, max_new=int(c["max_new"]))
    result = {"repo": repo, "checkpoint": ckpt, "backend": rt.backend,
              "load_s": load_s, "nparams": rt.nparams, "cases": [], "ok": True}
    for c in cases:
        src = bytes.fromhex(c["src_hex"])
        task = int(c["task"])
        max_new = int(c["max_new"])
        rec = {"name": c["name"], "repeats": [], "error": None}
        try:
            for _ in range(int(c.get("repeats", 1))):
                t0 = time.perf_counter()
                out = rt.lm_generate(task, src, max_new=max_new)
                dt = time.perf_counter() - t0
                rec["repeats"].append({
                    "elapsed_s": dt,
                    "out_hex": out.hex(),
                    "tokens": list(out),
                    "n_generated": len(out),
                })
        except Exception as e:
            rec["error"] = repr(e)
            result["ok"] = False
        result["cases"].append(rec)
    sys.stdout.write(json.dumps(result))


if __name__ == "__main__":
    main()
