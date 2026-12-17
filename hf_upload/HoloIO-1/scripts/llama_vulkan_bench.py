"""Benchmark HOLOIO GGUF on llama.cpp Vulkan server using raw token-ID prompts.

Run on AMD (uses requests/urllib; stdlib only):
  python llama_vulkan_bench.py [port]
"""
import json
import os
import sys
import time
import urllib.request

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8080
URL = f"http://127.0.0.1:{PORT}/completion"

BOS, EOS, SEP = 256, 257, 258
T_ECHO, T_FRAME, T_BT_HS, T_BT_MSG, T_TRACKER, T_CTX, T_ACK = 259, 260, 261, 262, 263, 264, 265


def complete(tokens, n_predict=80, timeout=60):
    body = json.dumps({
        "prompt": tokens, "n_predict": n_predict, "temperature": 0.0,
        "top_k": 1, "cache_prompt": False, "stream": False,
        "n_probs": 0, "repeat_penalty": 1.0, "min_p": 0.0, "top_p": 1.0,
        "return_tokens": True,
    }).encode()
    req = urllib.request.Request(URL, data=body, headers={"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        d = json.loads(r.read())
    dt = time.time() - t0
    toks = d.get("tokens", [])
    # stop token is excluded by default in tokens/content; use content/tokens
    toks = [t for t in toks if t != EOS]
    out = bytes(t & 0xFF for t in toks)
    return out, dt, d


def run_case(name, task, src, expected, n_predict=80):
    prompt = [BOS, task] + list(src) + [SEP]
    out, dt, raw = complete(prompt, n_predict=n_predict)
    rec = {
        "name": name, "prompt_tokens": len(prompt), "generated_tokens": len(out),
        "seconds": round(dt, 4), "tokens_per_s": round(len(out) / dt, 1) if dt > 0 else None,
        "exact_match": out == expected,
        "got_hex": out.hex()[:120], "want_hex": expected.hex()[:120],
        "timings": raw.get("timings"),
    }
    return rec


def main():
    cases = []
    p = b"hello vulkan \x00\xff!"
    cases.append(run_case("echo", T_ECHO, p, p, 64))
    p = b"abc123"
    cases.append(run_case("frame", T_FRAME, p, bytes([len(p)]) + p, 32))
    ih = bytes(range(40))
    cases.append(run_case("bt_hs", T_BT_HS, ih, b"\x13BitTorrent protocol" + b"\x00" * 8 + ih, 80))
    args = bytes(range(12))
    cases.append(run_case("bt_msg", T_BT_MSG, b"\x06" + args, b"\x00\x00\x00\x0d\x06" + args, 32))
    peer = bytes([192, 168, 2, 41, 0x1a, 0xe1])
    cases.append(run_case("tracker", T_TRACKER, peer, b"d8:intervali1800e5:peers6:" + peer + b"e", 48))
    src = bytes([0xaa, 1, 2, 3, 4, 0xbb, 5, 6, 7, 8, 0xaa])
    cases.append(run_case("ctx", T_CTX, src, bytes([1, 2, 3, 4]), 16))
    # multi-request throughput burst on echo
    p = b"vulkan throughput burst"
    prompt = [BOS, T_ECHO] + list(p) + [SEP]
    N = 20
    t0 = time.time()
    out, dt, raw = None, None, None
    ok = 0
    for _ in range(N):
        out, dt, raw = complete(prompt, n_predict=len(p) + 4)
        ok += (out == p)
    burst_s = time.time() - t0
    summary = {
        "server": URL, "cases": cases,
        "burst": {"requests": N, "ok": ok, "seconds": round(burst_s, 3),
                  "req_per_s": round(N / burst_s, 2),
                  "generated_tokens_per_s": round(N * len(p) / burst_s, 1)},
        "all_exact": all(c["exact_match"] for c in cases) and ok == N,
    }
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
