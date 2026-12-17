"""Keep AMD Radeon busy on the local Vulkan llama-server (HOLOIO-1) with bounded runtime.
Sends deterministic token-ID completion requests and checks output bytes = input bytes (echo)."""
import json, time, urllib.request
URL = "http://127.0.0.1:8080/completion"
PROMPT = [256, 259, 104, 105, 258]  # BOS, T_ECHO, 'h','i', SEP
EXPECTED = b"hi"
end = time.time() + 3600
ok = 0; err = 0; t0 = time.time(); last_log = 0
while time.time() < end:
    try:
        body = json.dumps({"prompt": PROMPT, "n_predict": 2, "temperature": 0.0, "top_k": 1, "top_p": 1.0, "min_p": 0.0, "cache_prompt": True, "stream": False, "return_tokens": True, "repeat_penalty": 1.0}).encode()
        req = urllib.request.Request(URL, data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            d = json.loads(r.read())
        toks = [t for t in d.get("tokens", []) if t != 257]
        if bytes(t & 0xFF for t in toks) == EXPECTED: ok += 1
        else: err += 1
    except Exception:
        err += 1; time.sleep(2)
    if time.time() - last_log >= 30:
        last_log = time.time()
        print(json.dumps({"elapsed_s": round(time.time()-t0,1), "ok": ok, "err": err, "req_s": round(ok/max(0.1, time.time()-t0),2)}), flush=True)
    time.sleep(0.15)
print(json.dumps({"done": True, "ok": ok, "err": err}), flush=True)
