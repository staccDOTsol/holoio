#!/usr/bin/env python3
"""Rolling HF upgrade monitor: checks newer commits/models, validates served manifest + receipt, emits candidate report.
Run on AMD/RunPod/any worker; never auto-overwrites live weights without gate checks."""
from __future__ import annotations
import json, pathlib, sys, time, urllib.request
ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "hf_upgrade_report.json"
REPOS = ["staccs/HoloIO-1", "staccs/HoloIO-2", "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF"]
BASELINE = {"staccs/HoloIO-1": "4b305218a4b784aadd6a798300b8c203f9a95a67",
            "staccs/HoloIO-2": "6940a4763bd3c57e3d1d95c0136dd9b22a308f1a",
            "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF": None}

def get_json(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": "holoio-rolling-upgrade/1"})
    with urllib.request.urlopen(req, timeout=timeout) as r: return json.load(r)

def fetch_text(url):
    req = urllib.request.Request(url, headers={"User-Agent": "holoio-rolling-upgrade/1"})
    with urllib.request.urlopen(req, timeout=20) as r: return r.read().decode("utf-8", "replace")

def validate_repo_candidate(repo, latest_commit):
    """Validate a newer HF candidate against gate/evidence requirements before any manifest rollout."""
    checks = {}; detail = {}
    try:
        tree = get_json(f"https://huggingface.co/api/models/{repo}/tree/main?recursive=true")
        paths = {x.get("path") for x in tree if isinstance(x, dict)}
        detail["files_count"] = len(paths)
        checks["readme_present"] = "README.md" in paths
        readme = fetch_text(f"https://huggingface.co/{repo}/resolve/main/README.md") if "README.md" in paths else ""
        import re as _re
        checks["no_canonical_manifest_claim"] = ("canonical=false" in readme.lower() or "canonical: false" in readme.lower() or "signed hash list" in readme.lower()) and not bool(_re.search(r"(?i)lists only canonical", readme))
        gate_count = None
        if "evidence/rebuild_gates.json" in paths:
            g = json.loads(fetch_text(f"https://huggingface.co/{repo}/resolve/main/evidence/rebuild_gates.json"))
            gate_count = g.get("pass_count"); detail["gate_pass_count"] = gate_count
            card_counts = [int(x) for x in _re.findall(r"(?i)pass_count\s*[:=]\s*(\d+)", readme)]
            checks["card_pass_count_matches_rebuild_gates"] = bool(card_counts and gate_count is not None and set(card_counts) == {int(gate_count)})
        else:
            checks["card_pass_count_matches_rebuild_gates"] = False
        if repo == "staccs/HoloIO-2":
            ev = "evidence/eval_holoio2_seed7007.json"
            checks["fresh_seed7007_eval_evidence_present"] = ev in paths
            if ev in paths:
                d = json.loads(fetch_text(f"https://huggingface.co/{repo}/resolve/main/{ev}"))
                h = d.get("heldout_exact", {})
                detail["fresh_eval"] = {"seed": d.get("heldout_seed"), "overall": h.get("overall"), "ok": h.get("ok"), "n": h.get("n")}
                checks["fresh_seed7007_valid"] = bool(d.get("heldout_seed") == 7007 and isinstance(h.get("n"), int) and h.get("n", 0) >= 400 and 0 < float(h.get("overall", 0)) <= 1)
            checks["gate_evidence_present"] = "evidence/rebuild_gates.json" in paths
            if "evidence/rebuild_gates.json" in paths:
                g = json.loads(fetch_text(f"https://huggingface.co/{repo}/resolve/main/evidence/rebuild_gates.json"))
                detail["gate_pass_count"] = g.get("pass_count")
                checks["gates_1_to_5_pass"] = bool(g.get("pass_count", 0) >= 5 and all(s.get("status") == "PASS" for s in g.get("steps", []) if s.get("step") in (1,2,3,4,5)))
            checks["card_states_fresh_seed_headline"] = bool("7007" in readme and "90.37" in readme or "seed 7007" in readme.lower())
            checks["card_states_not_exact"] = "not exact" in readme.lower()
        elif repo == "staccs/HoloIO-1":
            checks["eval_evidence_present"] = bool(("evidence/eval_final.json" in paths) or ("evidence/eval.json" in paths))
            checks["gate_evidence_present"] = "evidence/rebuild_gates.json" in paths
            if "evidence/rebuild_gates.json" in paths:
                g = json.loads(fetch_text(f"https://huggingface.co/{repo}/resolve/main/evidence/rebuild_gates.json"))
                detail["gate_pass_count"] = g.get("pass_count")
                checks["gates_1_to_5_pass"] = bool(g.get("pass_count", 0) >= 5)
            checks["pubkey_doc_present"] = "docs/HOLOIO1_PUBKEY.json" in paths
            checks["verify_script_present"] = "scripts/verify_holoio1.py" in paths
            checks["model_present"] = "model.safetensors" in paths
        else:
            # served non-HoloIO chat model (Qwen GGUF): replacing it requires a HoloIO manifest-gated model + eval evidence
            checks["manual_gate_check_required"] = False
            detail["reason"] = "non-HoloIO chat model candidate requires manual eval + manifest gating before rollout"
    except Exception as e:
        checks["validation_error_free"] = False
        detail["error"] = f"{type(e).__name__}: {e}"
    return {"repo": repo, "latest_commit": latest_commit, "checks": checks, "detail": detail,
            "rollout_ready": bool(checks) and all(checks.values()),
            "rollout_action": "none" if not (bool(checks) and all(checks.values())) else "operator may update docs/HOLOIO_MANIFEST.json + pin Solana memo, deploy holo-gw, rerun rebuild_gates.py/live_manifest_gating_probe.py/verify_holoio1.py"}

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
                cand = validate_repo_candidate(repo, rec["latest_commit"])
                cand["date"] = rec["date"]
                rep["candidates"].append(cand)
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
    rep["rollout_ready_candidates"] = [c for c in rep["candidates"] if c.get("rollout_ready")]
    rep["status"] = ("rollout_ready_candidate" if rep["rollout_ready_candidates"] else ("candidate_blocked" if rep["upgrade_available"] else "up_to_date"))
    rep["rollout_policy"] = "no automatic manifest/weight rollout; candidate must pass all gate/evidence checks and be deployed with pinned Solana manifest memo + rerun of rebuild_gates.py/live_manifest_gating_probe.py/verify_holoio1.py"
    OUT.parent.mkdir(parents=True, exist_ok=True); OUT.write_text(json.dumps(rep, indent=2))
    print(json.dumps(rep, indent=2)); return 0

if __name__ == "__main__":
    sys.exit(main())
