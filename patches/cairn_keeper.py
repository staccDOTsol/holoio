#!/usr/bin/env python3
"""Recursive Cairn run keeper: follows next_calls returned by the Cairn run API.
Multiple workers claim distinct runs using an in-memory active set + server exclude;
no static modulo sharding, so any queued run runs as soon as a worker is free."""
from __future__ import annotations

import json
import os
import pathlib
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

LOCAL = "http://127.0.0.1:17426"
TOKEN = pathlib.Path("/etc/cairn/keeper.token").read_text().strip()
WORKERS = max(1, min(8, int(os.environ.get("CAIRN_KEEPER_WORKERS", "3"))))
ACTIVE: set[str] = set()
ACTIVE_LOCK = threading.Lock()


def call(method: str, url: str, headers: dict | None, body):
    h = dict(headers or {})
    for k, v in list(h.items()):
        if isinstance(v, str):
            h[k] = v.replace("<keeper-token>", TOKEN)
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h.setdefault("Content-Type", "application/json")
    if not url.startswith("http://127.0.0.1:17426/"):
        raise RuntimeError("keeper refuses non-local url: " + url)
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw or b"{}")
        except Exception:
            return e.code, {"error": raw.decode("utf-8", "replace")[:300]}


def run_id_from_call(c) -> str:
    url = str((c or {}).get("url") or "")
    if "/runs/" in url:
        part = url.split("/runs/", 1)[1].split("/", 1)[0]
        if part.startswith("run_"):
            return part
    return ""


def worker(shard: int):
    while True:
        try:
            with ACTIVE_LOCK:
                ex = ",".join(sorted(ACTIVE))
            q = f"{LOCAL}/runs/next?shard=0&shards=1&exclude={urllib.parse.quote(ex)}"
            st, resp = call("GET", q, {"X-Cairn-Keeper-Token": TOKEN}, None)
            if st != 200:
                time.sleep(1.0)
                continue
            calls = resp.get("next_calls") or []
            if not calls:
                time.sleep(0.35)
                continue
            c = calls[0]
            rid = run_id_from_call(c)
            if rid:
                with ACTIVE_LOCK:
                    ACTIVE.add(rid)
            hops = 0
            try:
                while c:
                    st, resp = call(c["method"], c["url"], c.get("headers"), c.get("body"))
                    hops += 1
                    nxt = resp.get("next_calls") or []
                    rid = (resp.get("run") or {}).get("id") or rid
                    status = (resp.get("run") or {}).get("status")
                    if st != 200 or not nxt:
                        print(json.dumps({"shard": shard, "run_id": rid, "status": status, "hops": hops, "http": st,
                                          "event": (resp.get("run") or {}).get("last_event"), "error": (resp.get("run") or {}).get("last_error")}), flush=True)
                        break
                    c = nxt[0]
                    if c.get("rel") != "continue":
                        break
                    time.sleep(0.02)
            finally:
                if rid:
                    with ACTIVE_LOCK:
                        ACTIVE.discard(rid)
        except Exception as e:
            print(json.dumps({"shard": shard, "keeper_error": type(e).__name__ + ": " + str(e)[:200]}), flush=True)
            time.sleep(1.0)


def main() -> int:
    print(json.dumps({"keeper": "started", "workers": WORKERS, "dispatch": "exclude-set", "unix": int(time.time())}), flush=True)
    threads = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(WORKERS)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return 0


if __name__ == "__main__":
    sys.exit(main())
