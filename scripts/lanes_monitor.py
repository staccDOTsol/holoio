#!/usr/bin/env python3
"""Continuous HoloIO lanes monitor (M22): records whether every HoloIO lane stays active (never parked)."""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.request

OUT = pathlib.Path(os.environ.get("LANES_MONITOR_FILE", "/mnt/holosol/lanes_monitor.json"))
BENCH_CUR = pathlib.Path(os.environ.get("BENCH_STATE_DIR", "/mnt/holosol/bench") + "/current.json")
UNITS = [
    "holo-gw", "holoio-openai-adapter", "holoio-decision", "holoio-local-chat",
    "holoio-local-chat-abliterated", "holoio-local-ladder", "holowire-registry",
    "holoio-sign-proxy", "holoio-audio-ws", "holoio-grpc", "holoio-mime", "holoio-onnx",
    "holoio-webrtc", "holoio-bench-runner", "holoio-lm-eval-runner",
]
HTTP = {
    "holo-gw": "http://127.0.0.1:17430/health",
    "holoio-decision": "http://127.0.0.1:17427/holoio/v1/decision/health",
    "ladder": "http://127.0.0.1:19124/health",
    "local-chat": "http://127.0.0.1:19125/health",
    "local-chat-abliterated": "http://127.0.0.1:19126/health",
}


def http_ok(url: str, timeout: float = 4.0) -> tuple[bool, int]:
    for attempt in range(2):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as r:
                return (200 <= int(r.status) < 300), int(r.status)
        except Exception:
            if attempt == 0:
                time.sleep(0.2)
    return False, 0


def main() -> int:
    now = int(time.time())
    lanes = {}
    # systemd unit states on this node
    try:
        p = subprocess.run(["systemctl", "is-active"] + UNITS, capture_output=True, text=True, timeout=10)
        states = p.stdout.strip().splitlines()
    except Exception:
        states = []
    unit_state = {u: (states[i] if i < len(states) else "unknown") for i, u in enumerate(UNITS)}
    for u in UNITS:
        lanes[u] = {"active": unit_state.get(u) == "active", "state": unit_state.get(u), "kind": "systemd"}
    for name, url in HTTP.items():
        ok, st = http_ok(url)
        rec = lanes.setdefault(name, {"active": True, "kind": "http"})
        rec["http_url"] = url
        rec["http_status"] = st
        rec["http_ok"] = ok
        rec["active"] = bool(rec.get("active", True) and ok)
    # bench runners heartbeat from shared bench state
    bench = {"available": False, "runners": [], "status": None, "suites_done": None, "cycle_id": None}
    try:
        cur = json.loads(BENCH_CUR.read_text())
        runners = []
        for r in cur.get("runners") or []:
            hb = int(r.get("last_heartbeat_unix") or 0)
            runners.append({"box": r.get("box"), "last_heartbeat_unix": hb, "age_s": now - hb,
                            "fresh": (now - hb) <= 180, "last_item": r.get("last_item")})
        bench = {"available": True, "cycle_id": cur.get("cycle_id"), "status": cur.get("status"),
                 "suites_done": cur.get("suites_done"), "items_scored": cur.get("items_scored"),
                 "runners": runners,
                 "runners_active": sum(1 for x in runners if x.get("fresh")),
                 "all_runners_fresh": bool(runners) and all(x.get("fresh") for x in runners)}
    except Exception as e:
        bench["error"] = type(e).__name__ + ": " + str(e)[:120]
    bench_ok = bool(bench.get("available") and bench.get("all_runners_fresh") and bench.get("status") == "running")
    lanes["bench_runners"] = {"active": bench_ok, "kind": "bench_heartbeat", "runners": bench.get("runners")}
    all_active = all(bool(v.get("active")) for v in lanes.values())

    prev = {}
    if OUT.exists():
        try:
            prev = json.loads(OUT.read_text())
        except Exception:
            prev = {}
    samples = int(prev.get("samples_total") or 0) + 1
    paused = int(prev.get("paused_samples_total") or 0) + (0 if all_active else 1)
    consecutive = (int(prev.get("consecutive_active") or 0) + 1) if all_active else 0
    first = int(prev.get("first_sample_unix") or now)
    try:
        timer_active = subprocess.run(["systemctl", "is-active", "holoio-lanes-monitor.timer"], capture_output=True, text=True, timeout=5).stdout.strip() == "active"
    except Exception:
        timer_active = False
    obj = {
        "schema": "holoio/lanes-monitor/1", "updated_unix": now, "host": os.uname().nodename,
        "all_lanes_active": all_active, "samples_total": samples, "paused_samples_total": paused,
        "consecutive_active": consecutive, "first_sample_unix": first, "last_sample_unix": now,
        "lanes": lanes, "bench": bench, "monitor_timer_active": timer_active,
        "note": "Samples all HoloIO lanes every 30s; paused_samples_total counts samples where any lane was inactive or bench runners were stale.",
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(obj, indent=1) + "\n")
    os.replace(tmp, OUT)
    print(json.dumps({"schema": obj["schema"], "updated_unix": now, "all_lanes_active": all_active, "samples_total": samples,
                      "paused_samples_total": paused, "consecutive_active": consecutive}))
    return 0 if all_active else 1


if __name__ == "__main__":
    raise SystemExit(main())
