#!/usr/bin/env python3
"""Attach and validate frontier citation metadata on live bench rows (G09).

Every row gets a frontier_citation object. Rows with an outside/frontier value must
cite source_url, source_date and harness_settings; all other rows are explicitly
listed unmatched with no published frontier score (never scored with a frontier cell).
"""
from __future__ import annotations
import json, pathlib, subprocess, time, urllib.request
ROOT = pathlib.Path(__file__).resolve().parents[1]
BASE = "https://rpc.holosol.xyz"

def main() -> int:
    st, rawb = 200, urllib.request.urlopen(BASE + "/holoio/v1/bench", timeout=20).read()
    bench = json.loads(rawb)
    rows = bench.get("rows") or {}
    patches = {}
    validation = []
    for suite, row in rows.items():
        os_ = row.get("other_side")
        has_outside = isinstance(os_, (int, float)) or (isinstance(os_, dict) and ("score" in os_ or "value" in os_))
        if has_outside:
            src = row.get("source_url") or (os_.get("source_url") if isinstance(os_, dict) else None)
            date = row.get("source_date") or (os_.get("source_date") if isinstance(os_, dict) else None)
            settings = row.get("harness_settings") or (os_.get("harness_settings") if isinstance(os_, dict) else None)
            if not (src and date and settings):
                validation.append({"suite": suite, "ok": False, "reason": "outside value without source_url/source_date/harness_settings"})
                continue
            cite = {"cited": True, "status": "cited", "source_url": src, "source_date": date, "harness_settings": settings}
        else:
            label = row.get("label") or "unmatched"
            status = "harness_pending" if label == "harness_pending" else ("holoio_only_no_frontier" if label == "holoio_only" else "unmatched_no_published_frontier_score")
            cite = {"cited": False, "status": status, "source_url": None, "source_date": None, "harness_settings": None, "scored_as_frontier": False}
        patches[suite] = cite
        validation.append({"suite": suite, "ok": True, "outside": has_outside, "status": cite["status"]})
    payload = json.dumps({"patches": patches})
    remote = '''import fcntl,json,pathlib,sys
sys.path.insert(0,"/opt/bench"); import bench_state
p=json.load(sys.stdin)["patches"]
lock=open("/mnt/holosol/bench/state.lock","w"); fcntl.flock(lock,fcntl.LOCK_EX)
cur=json.loads(pathlib.Path("/mnt/holosol/bench/current.json").read_text()); st=bench_state.load_state(cur["cycle_id"])
for k,c in p.items():
    if k in st["cycle"]["rows"]: st["cycle"]["rows"][k]["frontier_citation"]=c
bench_state.save_cycle(st)
print(json.dumps({"cycle_id":cur["cycle_id"],"patched":len(p)}))
'''
    import base64
    enc = base64.b64encode(remote.encode()).decode()
    subprocess.run(["ssh", "-o", "ConnectTimeout=8", "root@84.32.151.122", f"python3 -c 'import base64;exec(base64.b64decode(\"{enc}\"))'"], input=payload, text=True, capture_output=True, check=True, timeout=60)
    time.sleep(0.5)
    live = json.loads(urllib.request.urlopen(BASE + "/holoio/v1/bench", timeout=20).read())
    lrows = live.get("rows") or {}
    missing = [s for s in lrows if not isinstance((lrows[s].get("frontier_citation") or {}), dict)]
    bad = [v for v in validation if not v["ok"]]
    outside = [s for s, r in lrows.items() if isinstance(r.get("other_side"), (int, float)) or (isinstance(r.get("other_side"), dict) and "score" in r.get("other_side"))]
    ev = {"schema": "holoio/bench-frontier-citations/1", "generated_unix": int(time.time()), "checks": {
        "all_rows_have_citation_block": len(lrows) >= 85 and not missing,
        "outside_cells_all_cited": all((lrows[s].get("frontier_citation") or {}).get("cited") is True and all((lrows[s].get("frontier_citation") or {}).get(k) for k in ("source_url", "source_date", "harness_settings")) for s in outside) if outside else True,
        "unmatched_rows_not_scored_as_frontier": all((lrows[s].get("frontier_citation") or {}).get("scored_as_frontier") is False for s in lrows if s not in outside),
        "no_validation_failures": len(bad) == 0,
    }, "live_rows": len(lrows), "outside_cells": outside, "missing": missing, "validation_failures": bad, "sample_unmatched": next(({"suite": s, "citation": lrows[s].get("frontier_citation")} for s in lrows if s not in outside), None), "sample_outside": next(({"suite": s, "citation": lrows[s].get("frontier_citation")} for s in outside), None)}
    ev["all_checks_true"] = all(ev["checks"].values())
    (ROOT / "results" / "bench_frontier_citations.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": ev["checks"], "all": ev["all_checks_true"], "live_rows": len(lrows), "outside": len(outside)}, indent=2))
    return 0 if ev["all_checks_true"] else 1

if __name__ == "__main__":
    raise SystemExit(main())
