#!/usr/bin/env python3
"""Recursive Cairn run keeper: follows next_calls returned by the Cairn run API
until each active run completes (or blocks on budget/payment). Runs on lt-1."""
from __future__ import annotations

import json
import pathlib
import sys
import time
import urllib.error
import urllib.request

LOCAL = "http://127.0.0.1:17426"
TOKEN = pathlib.Path("/etc/cairn/keeper.token").read_text().strip()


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
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw or b"{}")
        except Exception:
            return e.code, {"error": raw.decode("utf-8", "replace")[:300]}


def main() -> int:
    print(json.dumps({"keeper": "started", "unix": int(time.time())}), flush=True)
    while True:
        try:
            st, resp = call("GET", LOCAL + "/runs/next", {"X-Cairn-Keeper-Token": TOKEN}, None)
            if st != 200:
                time.sleep(1.0)
                continue
            calls = resp.get("next_calls") or []
            if not calls:
                time.sleep(0.4)
                continue
            # recursively follow each returned API call until no more next_calls
            c = calls[0]
            hops = 0
            while c:
                st, resp = call(c["method"], c["url"], c.get("headers"), c.get("body"))
                hops += 1
                nxt = resp.get("next_calls") or []
                rid = (resp.get("run") or {}).get("id")
                status = (resp.get("run") or {}).get("status")
                if st != 200 or not nxt:
                    print(json.dumps({"run_id": rid, "status": status, "hops": hops, "http": st, "event": (resp.get("run") or {}).get("last_event"), "error": (resp.get("run") or {}).get("last_error")}), flush=True)
                    break
                c = nxt[0]
                if c.get("rel") != "continue":
                    break
                time.sleep(0.03)
        except Exception as e:
            print(json.dumps({"keeper_error": type(e).__name__ + ": " + str(e)[:200]}), flush=True)
            time.sleep(1.0)


if __name__ == "__main__":
    sys.exit(main())
