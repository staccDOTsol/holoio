"""Minimal llama.cpp /completion client meant to be copied to the AMD box.

Reads a JSON job from stdin, sends each raw token-ID prompt to the local
llama-server over HTTP, and prints one JSON document on stdout.

Job schema:
  {
    "url": "http://127.0.0.1:8080/completion",
    "timeout": 120,
    "warmup": 1,                      # request to send once before timing (optional)
    "cases": [
      {"name": "...", "prompt": [256, 259, ...], "n_predict": 74, "repeats": 3}
    ]
  }

Uses only the Python standard library (urllib/json/time) so it runs under the
AMD fullstacc-factory venv without extra packages.
"""
import json
import sys
import time
import urllib.request

EOS = 257


def complete(url, prompt, n_predict, timeout):
    body = json.dumps({
        "prompt": prompt,
        "n_predict": int(n_predict),
        "temperature": 0.0,
        "top_k": 1,
        "top_p": 1.0,
        "min_p": 0.0,
        "repeat_penalty": 1.0,
        "presence_penalty": 0.0,
        "frequency_penalty": 0.0,
        "seed": 1234,
        "cache_prompt": False,
        "stream": False,
        "n_probs": 0,
        "return_tokens": True,
    }).encode()
    req = urllib.request.Request(url, data=body,
                                 headers={"Content-Type": "application/json"})
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    elapsed = time.perf_counter() - t0
    d = json.loads(raw)
    toks = list(d.get("tokens", []))
    # llama-server appends EOS to `tokens` when it stops on EOS; the runtime
    # stops without emitting EOS, so drop trailing/all EOS tokens for bytes.
    non_eos = [t for t in toks if t != EOS]
    out_bytes = bytes(t & 0xFF for t in non_eos)
    return {
        "elapsed_s": elapsed,
        "tokens": non_eos,
        "raw_tokens": toks,
        "out_hex": out_bytes.hex(),
        "server_timings": d.get("timings"),
        "tokens_predicted": d.get("tokens_predicted"),
        "tokens_evaluated": d.get("tokens_evaluated"),
        "stop": d.get("stop"),
        "stop_type": d.get("stop_type"),
    }


def main():
    job = json.loads(sys.stdin.read())
    url = job.get("url", "http://127.0.0.1:8080/completion")
    timeout = float(job.get("timeout", 120))
    cases = job.get("cases", [])
    result = {"url": url, "cases": [], "ok": True}
    warmup = int(job.get("warmup", 1))
    if warmup > 0 and cases:
        c = cases[0]
        try:
            for _ in range(warmup):
                complete(url, c["prompt"], c["n_predict"], timeout)
        except Exception as e:  # pragma: no cover
            result["warmup_error"] = repr(e)
    for case in cases:
        rec = {"name": case["name"], "repeats": [], "error": None}
        try:
            for _ in range(int(case.get("repeats", 1))):
                rec["repeats"].append(
                    complete(url, case["prompt"], case["n_predict"], timeout))
        except Exception as e:
            rec["error"] = repr(e)
            result["ok"] = False
        result["cases"].append(rec)
    sys.stdout.write(json.dumps(result))


if __name__ == "__main__":
    main()
