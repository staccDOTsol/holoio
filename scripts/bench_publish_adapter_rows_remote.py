#!/usr/bin/env python3
"""Remote publisher (run on lt-1): merge adapter conformance rows into /opt/bench/index.json
and the current bench cycle via bench_state.save_cycle. Reads JSON payload from stdin."""
from __future__ import annotations

import fcntl
import json
import pathlib
import shutil
import sys
import time

sys.path.insert(0, "/opt/bench")
import bench_state  # noqa: E402


def main():
    payload = json.load(sys.stdin)
    lock = open("/mnt/holosol/bench/state.lock", "w")
    fcntl.flock(lock, fcntl.LOCK_EX)
    index_path = pathlib.Path("/opt/bench/index.json")
    idx = json.loads(index_path.read_text())
    suites = idx["suites"]
    by = {s["suite"]: s for s in suites}
    for e in payload.get("index_entries") or []:
        if e["suite"] not in by:
            suites.append(e)
            by[e["suite"]] = e
        else:
            by[e["suite"]].update(e)
    shutil.copyfile(index_path, str(index_path) + ".bak-adapter-" + str(int(time.time())))
    index_path.write_text(json.dumps(idx, indent=2) + "\n")
    cur = json.loads(pathlib.Path("/mnt/holosol/bench/current.json").read_text())
    cid = cur["cycle_id"]
    st = bench_state.load_state(cid)
    for r in payload.get("rows") or []:
        st["cycle"]["rows"][r["suite"]] = r
        st["row_status"][r["suite"]] = "done"
        st.setdefault("lat", {})[r["suite"]] = []
    st["cycle"]["index_suites"] = len(suites)
    bench_state.save_cycle(st)
    c = st["cycle"]
    print(json.dumps({"cycle_id": cid, "index_suites": c["index_suites"], "rows": len(c["rows"]), "counts": c["counts"],
                      "suites_done": c["suites_done"], "items_scored": c["items_scored"], "adapter_rows": len(payload.get("rows") or [])}))


if __name__ == "__main__":
    main()
