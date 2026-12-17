"""REBUILD v0.2 gated-order checker.

A step counts as PASS only when its named check (tests + machine-readable
evidence) is actually green — not when a worker exits or writes RESULT.md.
Step N is BLOCKED unless step N-1 PASSed. Emits results/rebuild_gates.json.
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
WORK = pathlib.Path("/Users/stacc/holoio-swarm/workers")
PY = "/Users/stacc/holoio/.venv/bin/python"
OUT = ROOT / "results" / "rebuild_gates.json"

# (step, name, worker, test_cmd, json_checks)
# json_checks: list of (relative path, extractor description) handled below
STEPS = [
    (1, "X-Holo-Receipt header on aichat + holo-gw (manifest /v1/models)", "w20_receipt_headers",
     [PY, "-m", "unittest", "tests.test_gateway_receipt", "-v"],
     ("results/gateway_receipt_demo.json", "checks")),
    (2, "qwg/cairn/1 + swarm keys on graph; stale vouch/tips ignored; fresh-cairn bond; paid relay", "w25_graph_vouch_stake",
     [PY, "-m", "unittest", "tests.test_graph_bus", "-v"],
     ("results/graph_bus_demo.json", "checks")),
    (3, "Anchor timer on chi-1 (1-min merkle root memo)", "w21_anchor_timer",
     [PY, "-m", "unittest", "tests.test_anchor_clock", "-v"],
     ("results/anchor_clock_sim.json", "all_checks")),
    (4, "FTL verify simulate-as-verify (first real measurement); gate = five SPEC 10 first-test checks", "w22_ftl_verify",
     [PY, "-m", "unittest", "tests.test_ftl_verify", "-v"],
     ("results/ftl_verify_sim.json", "all_checks")),
    (5, "Manifest-driven /v1/models (Arrow over manifest(S))", "w20_receipt_headers",
     [PY, "-m", "unittest", "tests.test_gateway_receipt", "-v"],
     ("results/gateway_receipt_demo.json", "checks")),
    (6, "qwencoin expert_hash: cost measurement at 10 vs 100 experts first; header rule only if scales", "w24_expert_hash_header",
     [PY, "-m", "unittest", "tests.test_pow_cost", "-v"],
     ("results/pow_cost_measurement.json", "checks")),
    (7, "hfindex intake: Arrow fingerprint + claim cairns", "w23_hfindex_intake",
     [PY, "-m", "unittest", "tests.test_hfindex_intake", "-v"],
     ("results/hfindex_sim.json", "all_checks")),
]




def _live_gateway_header_check():
    """Live check: X-Holo-Receipt must be present on aichat.fyi /v1/models AND holo-gw (rpc.holosol.xyz)."""
    import urllib.request
    out = {}
    for name, url in [("aichat_v1_models", "https://aichat.fyi/v1/models"),
                      ("holo_gw_rpc", "https://rpc.holosol.xyz/")]:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "holoio-gate/1.0"})
            with urllib.request.urlopen(req, timeout=12) as r:
                hdrs = {k.lower(): v for k, v in r.headers.items()}
                out[name] = {"reachable": True, "http": r.status,
                             "x_holo_receipt": "x-holo-receipt" in hdrs,
                             "header_names": sorted(k for k in hdrs if "receipt" in k or "holo" in k)}
        except Exception as e:  # noqa: BLE001
            out[name] = {"reachable": False, "error": f"{type(e).__name__}: {e}", "x_holo_receipt": False}
    out["live_header_deployed"] = all(v.get("x_holo_receipt") for v in out.values())
    return out


def check_all_true(val):
    if isinstance(val, bool):
        return val
    if isinstance(val, dict):
        return len(val) > 0 and all(bool(x) for x in val.values())
    return bool(val)


MAC2_WORKERS = {"w4_first_test", "w5_holoio2", "w6_xmem_cluster", "w7_gguf_gpu", "w8_docs_evidence",
                "w9_cairns", "w12_sdk_py", "w14_spotcheck", "w16_payment_split", "w18_web_demo",
                "w21_anchor_timer", "w23_hfindex_intake", "w25_graph_vouch_stake"}


def _is_local(worker):
    return worker not in MAC2_WORKERS


def _read_remote_or_local(worker, rel):
    if _is_local(worker):
        ep = WORK / worker / rel
        return ep.read_text() if ep.exists() else None
    r = subprocess.run(["ssh", "-o", "BatchMode=yes", "mac2", f"cat ~/holoio-swarm/workers/{worker}/{rel} 2>/dev/null"],
                       capture_output=True, text=True, timeout=30)
    return r.stdout if r.returncode == 0 and r.stdout.strip() else None


def _run_tests(worker, test_cmd):
    if _is_local(worker):
        p = subprocess.run(test_cmd, cwd=str(WORK / worker), capture_output=True, text=True, timeout=180)
        return p.returncode == 0, "\n".join((p.stderr or p.stdout).strip().splitlines()[-4:])
    # remote mac2 worker: test_cmd format [PY, -m, unittest, <mod>, -v]
    mod = test_cmd[3] if len(test_cmd) > 3 else ""
    cmd = f"cd ~/holoio-swarm/workers/{worker} && {PY} -m unittest {mod} -v"
    p = subprocess.run(["ssh", "-o", "BatchMode=yes", "mac2", cmd], capture_output=True, text=True, timeout=180)
    return p.returncode == 0, "\n".join((p.stderr or p.stdout).strip().splitlines()[-4:])


def run_step(step, name, worker, test_cmd, evidence):
    rec = {"step": step, "name": name, "worker": worker, "status": "BLOCKED", "checks": {}}
    if not _is_local(worker):
        r = subprocess.run(["ssh", "-o", "BatchMode=yes", "mac2", f"test -d ~/holoio-swarm/workers/{worker}"],
                           capture_output=True, timeout=20)
        if r.returncode != 0:
            rec["checks"]["worker_dir"] = False
            rec["reason"] = "worker dir missing on mac1 and mac2"
            return rec
    rec["location"] = "mac1" if _is_local(worker) else "mac2"
    try:
        ok, tail = _run_tests(worker, test_cmd)
        rec["checks"]["tests_rc0"] = ok
        rec["tests_tail"] = tail
    except Exception as e:  # noqa: BLE001
        rec["checks"]["tests_rc0"] = False
        rec["tests_tail"] = f"{type(e).__name__}: {e}"
    rel, field = evidence
    try:
        txt = _read_remote_or_local(worker, rel)
        if txt is not None:
            data = json.loads(txt)
            ok = check_all_true(data.get(field))
            rec["checks"]["evidence_all_true"] = ok
        else:
            rec["checks"]["evidence_all_true"] = False
    except Exception as e:  # noqa: BLE001
        rec["checks"]["evidence_all_true"] = False
        rec["evidence_error"] = str(e)
    if step == 2:
        indep = ROOT / "results" / "e2e" / "w25_old_vouch_tip_zero.json"
        try:
            rec["checks"]["independent_old_vouch_tip_zero_all_checks"] = bool(json.loads(indep.read_text()).get("all_checks")) if indep.exists() else False
        except Exception:
            rec["checks"]["independent_old_vouch_tip_zero_all_checks"] = False
    if all(rec["checks"].values()):
        rec["status"] = "PASS"
    else:
        rec["reason"] = "named check not green (worker may still be running)"
    return rec


def main():
    results = []
    prev_pass = True
    gate1 = None
    for step, name, worker, test_cmd, evidence in STEPS:
        if step == 1:
            rec = run_step(step, name, worker, test_cmd, evidence)
            gate1 = rec["status"] == "PASS"
            prev_pass = gate1
            results.append(rec)
            continue
        # step 4 also requires SPEC 10 first-test named check (w4)
        if step == 4:
            ft_ok = False
            try:
                txt = _read_remote_or_local("w4_first_test", "results/spec_first_test.json")
                ft_ok = bool(json.loads(txt).get("all_checks_true")) if txt else False
            except Exception:
                ft_ok = False
            if not prev_pass:
                results.append({"step": step, "name": name, "worker": worker, "status": "BLOCKED",
                                "reason": f"previous step (step {step-1}) not PASS; first_test_checks={ft_ok}"})
                prev_pass = False
                continue
            rec = run_step(step, name, worker, test_cmd, evidence)
            rec["checks"]["spec10_first_test_all_checks_true"] = ft_ok
            rec["status"] = "PASS" if all(rec["checks"].values()) else "BLOCKED"
            prev_pass = rec["status"] == "PASS"
            results.append(rec)
            continue
        if not prev_pass:
            rec = {"step": step, "name": name, "worker": worker, "status": "BLOCKED",
                   "reason": f"previous step (step {step-1}) not PASS"}
            if step == 6:
                try:
                    r = subprocess.run(["ssh", "-o", "BatchMode=yes", "mac2", "test -d ~/holoio-swarm/workers/w24_expert_hash_header"], capture_output=True, timeout=10)
                    # w24 is local on mac1
                except Exception:
                    pass
                w24j = WORK / "w24_expert_hash_header" / "results" / "pow_cost_measurement.json"
                if w24j.exists():
                    d = json.loads(w24j.read_text())
                    rec["measurement_decision"] = d.get("recommendation", {}).get("decision")
                    rec["measurement_note"] = "measurement complete; header rule dropped per recommendation; gated behind steps 1-5"
            results.append(rec)
            prev_pass = False
            continue
        rec = run_step(step, name, worker, test_cmd, evidence)
        if step == 5:
            live = _live_gateway_header_check()
            rec["live_gateway_check"] = live
            rec["checks"]["live_X-Holo-Receipt_on_aichat_and_holo_gw"] = bool(live.get("live_header_deployed"))
            if rec["status"] == "PASS" and not live.get("live_header_deployed"):
                rec["status"] = "BLOCKED"
                rec["reason"] = "live X-Holo-Receipt header not present on aichat.fyi/v1/models and/or rpc.holosol.xyz (local demo only)"
        prev_pass = rec["status"] == "PASS"
        results.append(rec)
    try:
        ft_txt = _read_remote_or_local("w4_first_test", "results/spec_first_test.json")
        spec10 = bool(json.loads(ft_txt).get("all_checks_true")) if ft_txt else False
    except Exception:
        spec10 = False
    try:
        live_gw = _live_gateway_header_check()
    except Exception as e:  # noqa: BLE001
        live_gw = {"live_header_deployed": False, "error": str(e)}
    out = {"gated_order": "REBUILD v0.2: step N starts only after step N-1 named check PASS",
           "gate1_receipt_headers_pass_local_demo": bool(gate1),
           "gate1_scope": "LOCAL DEMO ONLY — not deployed to live aichat.fyi / rpc.holosol.xyz",
           "live_gateway_header_probe": live_gw,
           "gate5_hard_condition": "step 5 cannot PASS until X-Holo-Receipt is live on both aichat.fyi/v1/models and holo-gw (rpc.holosol.xyz)",
           "spec10_offline_first_test_harness_all_checks_true": spec10,
           "spec10_note": "separate offline prerequisite check; REBUILD order step 4 is FTL simulate-as-verify (not started until step 3 passes); SPEC 10 does not unlock FTL",
           "steps": results,
           "pass_count": sum(1 for r in results if r["status"] == "PASS")}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, indent=2))
    for r in results:
        print(f"STEP {r['step']}: {r['status']:7s} {r['name'][:65]} | {r.get('reason','')}")
    print("gate1_local_demo:", out["gate1_receipt_headers_pass_local_demo"], "live_header_deployed:", out.get("live_gateway_header_probe", {}).get("live_header_deployed"), "pass_count:", out["pass_count"], "->", OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
