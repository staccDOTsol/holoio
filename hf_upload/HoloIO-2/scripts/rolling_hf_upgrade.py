#!/usr/bin/env python3
"""Rolling HF upgrade monitor: checks newer commits/models, validates served manifest + receipt, emits candidate report.
Run on AMD/RunPod/any worker; never auto-overwrites live weights without gate checks."""
from __future__ import annotations
import json, pathlib, sys, time, urllib.request
ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "hf_upgrade_report.json"
REPOS = ["staccs/HoloIO-1", "staccs/HoloIO-2", "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF"]
BASELINE = {"staccs/HoloIO-1": "8a00ee184c83068c49620654cd9cd38a3cc6c9a5",
            "staccs/HoloIO-2": "9e638f5b94e91b1d62f9ddbb5296c6fd8ab995e5",
            "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF": None}

def get_json(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": "holoio-rolling-upgrade/1"})
    with urllib.request.urlopen(req, timeout=timeout) as r: return json.load(r)

def main():
    import socket
    rep = {"schema": "holoio/rolling_hf_upgrade/1", "probe_host": socket.gethostname(), "checked_at_unix": int(time.time()), "repos": {}, "candidates": [], "live_checks": {}}
    for repo in REPOS:
        rec = {"baseline_commit": BASELINE.get(repo)}
        try:
            d = get_json(f"https://huggingface.co/api/models/{repo}/commits/main")
            if isinstance(d, list): d = d[0] if d else {}
            rec["latest_commit"] = d.get("id") or d.get("oid"); rec["date"] = d.get("date"); rec["title"] = d.get("title")
            rec["newer_than_baseline"] = bool(rec["latest_commit"] and rec["baseline_commit"] and rec["latest_commit"] != rec["baseline_commit"])
            if rec["newer_than_baseline"]:
                rep["candidates"].append({"repo": repo, "latest_commit": rec["latest_commit"], "date": rec["date"], "action": "review card/evidence then rerun gates before rollout"})
        except Exception as e:
            rec["error"] = f"{type(e).__name__}: {e}"
        rep["repos"][repo] = rec
    # live gate/manifest/endpoint checks (holosol)
    try:
        m = get_json("https://rpc.holosol.xyz/v1/models")
        ids = [x.get("id") for x in m.get("data", [])]
        rep["live_checks"]["v1_models_ids"] = ids
        rep["live_checks"]["manifest_slot"] = m.get("manifest", {}).get("slot")
        rep["live_checks"]["manifest_sha256"] = m.get("manifest", {}).get("sha256")
        rep["live_checks"]["manifest_lists_only_holoio1"] = ids == ["holoio-1"]
    except Exception as e:
        rep["live_checks"]["v1_models_error"] = f"{type(e).__name__}: {e}"
    try:
        req = urllib.request.Request("https://rpc.holosol.xyz/holoio/v1/run?task=ack&src=000000070040", headers={"User-Agent": "holoio-rolling-upgrade/1"})
        with urllib.request.urlopen(req, timeout=15) as r:
            body = json.loads(r.read()); hdr = r.headers.get("X-Holo-Receipt", "")
        rec = json.loads(__import__("base64").urlsafe_b64decode(hdr.split(".")[2] + "=="))
        rep["live_checks"]["holoio1_receipt"] = {"prefix_ok": hdr.startswith("hr1."), "sig_alg": rec.get("sig_alg"), "slot": rec.get("slot"), "model_sha": rec.get("model_sha"), "output_sha": rec.get("output_sha"), "output_matches": body.get("output_sha") == rec.get("output_sha")}
    except Exception as e:
        rep["live_checks"]["holoio1_error"] = f"{type(e).__name__}: {e}"
    rep["upgrade_available"] = bool(rep["candidates"])
    rep["status"] = "candidate_found" if rep["upgrade_available"] else "up_to_date"
    OUT.parent.mkdir(parents=True, exist_ok=True); OUT.write_text(json.dumps(rep, indent=2))
    print(json.dumps(rep, indent=2)); return 0

if __name__ == "__main__":
    sys.exit(main())
