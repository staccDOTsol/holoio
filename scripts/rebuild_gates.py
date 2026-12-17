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




def decode_hr1_receipt(value):
    """Decode an hr1 w20-style X-Holo-Receipt header. Returns (receipt_dict, error)."""
    import base64, json as _json, re
    if not isinstance(value, str) or not value.startswith("hr1."):
        return None, "not hr1.<key_id>.<payload_b64>.<mac_b64> (got timestamp+random or unknown format)"
    parts = value.split(".")
    if len(parts) != 4:
        return None, "hr1 must have exactly 4 dot-separated parts"
    _p, key_id, payload_b64, mac_b64 = parts
    if not re.match(r"^[A-Za-z0-9_-]{1,32}$", key_id) or not mac_b64:
        return None, "bad key_id or mac"
    try:
        pad = "=" * (-len(payload_b64) % 4)
        raw = base64.urlsafe_b64decode(payload_b64 + pad)
        obj = _json.loads(raw.decode("utf-8"))
    except Exception as e:  # noqa: BLE001
        return None, f"payload decode failed: {type(e).__name__}"
    if not isinstance(obj, dict):
        return None, "payload is not an object"
    # canonical JSON check (sorted keys, tight separators, UTF-8)
    canon = _json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
    if canon != raw:
        return None, "payload is not canonical JSON"
    required = {"v", "kind", "id", "slot", "f", "body", "payment", "verification"}
    missing = sorted(required - set(obj))
    if missing:
        return None, f"missing receipt fields: {missing}"
    if obj.get("v") != "holo/receipt/1":
        return None, f"bad receipt version {obj.get('v')!r}"
    if obj.get("kind") not in ("inference", "rpc"):
        return None, "bad kind"
    if not isinstance(obj.get("slot"), int) or isinstance(obj.get("slot"), bool) or obj["slot"] < 0:
        return None, "slot must be a non-negative finalized integer"
    if not isinstance(obj.get("f"), str) or not re.match(r"^holo-f/[0-9]+$", obj["f"]):
        return None, "bad f version"
    if not isinstance(obj.get("body"), str) or not re.match(r"^[0-9a-f]{64}$", obj["body"]):
        return None, "body must be sha256 hex"
    if obj.get("payment") is not None and not isinstance(obj.get("payment"), dict):
        return None, "payment must be null or object"
    ver = obj.get("verification")
    if not isinstance(ver, dict) or set(ver) != {"status", "ref"} or ver.get("status") not in ("unverified", "pending", "verified", "failed"):
        return None, "verification must be {status,ref}"
    if ver["status"] == "unverified":
        if ver["ref"] is not None:
            return None, "unverified verification ref must be null"
    elif not isinstance(ver["ref"], str) or not ver["ref"]:
        return None, "verification ref required when status != unverified"
    if "manifest" in obj and obj["manifest"] is not None and not isinstance(obj["manifest"], (str, dict)):
        return None, "manifest must be string or object"
    return obj, None


def verify_hr1_mac(value, keys):
    """Verify HMAC-SHA256 of an hr1 header against {key_id: hex_key}. Returns (ok, key_id, err)."""
    import base64, hashlib, hmac
    try:
        parts = value.split(".")
        if len(parts) != 4 or parts[0] != "hr1":
            return False, None, "not hr1"
        kid = parts[1]
        if kid not in keys:
            return False, kid, f"unknown key id {kid!r}"
        key = bytes.fromhex(keys[kid])
        mac_b64 = parts[3]
        pad = "=" * (-len(mac_b64) % 4)
        got = base64.urlsafe_b64decode(mac_b64 + pad)
        exp = hmac.new(key, f"hr1.{kid}.{parts[2]}".encode("ascii"), hashlib.sha256).digest()
        return hmac.compare_digest(got, exp), kid, (None if hmac.compare_digest(got, exp) else "HMAC mismatch")
    except Exception as e:  # noqa: BLE001
        return False, None, f"{type(e).__name__}: {e}"


def _fetch_url(url):
    import urllib.request, hashlib
    req = urllib.request.Request(url, headers={"User-Agent": "holoio-gate/1.1"})
    with urllib.request.urlopen(req, timeout=12) as r:
        body = r.read()
        hdrs = {k.lower(): v for k, v in r.headers.items()}
        return r.status, hdrs, body, hashlib.sha256(body).hexdigest()


def _live_gateway_header_check():
    """Check signed hr1 X-Holo-Receipt fields (payment/verification/slot/f/body), HMAC and body commitment."""
    import hashlib, json as _json, pathlib
    keys = {}
    try:
        kp = pathlib.Path.home() / ".config" / "holoio" / "receipt_keys.json"
        if kp.exists():
            keys = _json.loads(kp.read_text())
    except Exception:  # noqa: BLE001
        keys = {}
    out = {}
    for name, url in [("aichat_v1_models", "https://aichat.fyi/v1/models"),
                      ("holo_gw_rpc", "https://rpc.holosol.xyz/")]:
        rec = {"reachable": False, "header_present": False, "signed_receipt_format": False,
               "receipt_fields_valid": False, "body_commitment_matches": False,
               "replay_body_matches": False, "replayable": False, "valid_signed_receipt": False}
        try:
            status, hdrs, body, digest = _fetch_url(url)
            rec.update({"reachable": True, "http": status, "header_names": sorted(k for k in hdrs if "receipt" in k or "holo" in k)})
            val = hdrs.get("x-holo-receipt")
            rec["header_present"] = val is not None
            rec["x_holo_receipt"] = val is not None
            if val is None:
                rec["error"] = "x-holo-receipt header absent"
            else:
                rec["header_sample"] = val[:160]
                obj, err = decode_hr1_receipt(val)
                if err is not None:
                    rec["receipt_error"] = err
                    rec["note"] = "header present only (temporary timestamp+random value); not a signed three-field receipt, not replayable"
                else:
                    rec["signed_receipt_format"] = True
                    rec["receipt"] = {k: obj.get(k) for k in ("v", "kind", "id", "slot", "f", "body", "payment", "verification")}
                    rec["receipt_fields_valid"] = True
                    rec["body_commitment_matches"] = (obj["body"] == digest)
                    ok_mac, kid, merr = verify_hr1_mac(val, keys)
                    rec["key_id"] = kid
                    rec["signature_valid"] = bool(ok_mac)
                    if merr:
                        rec["signature_error"] = merr
                    # refetch: deterministic endpoints should reproduce body; dynamic fields may differ but
                    # the receipt still commits the exact bytes served on this request (body_commitment_matches).
                    try:
                        st2, _h2, body2, digest2 = _fetch_url(url)
                        rec["replay_http"] = st2
                        rec["refetch_body_matches"] = bool(digest == digest2 and obj["body"] == digest2)
                    except Exception as e2:  # noqa: BLE001
                        rec["replay_error"] = f"{type(e2).__name__}: {e2}"
                    rec["replayable"] = bool(rec["receipt_fields_valid"] and rec["body_commitment_matches"] and rec["signature_valid"])
                    rec["valid_signed_receipt"] = bool(rec["signed_receipt_format"] and rec["replayable"])
        except Exception as e:  # noqa: BLE001
            rec["error"] = f"{type(e).__name__}: {e}"
        out[name] = rec
    out["live_header_deployed"] = all(v.get("header_present") for v in out.values() if isinstance(v, dict) and "header_present" in v)
    out["live_receipts_valid_and_replayable"] = all(v.get("valid_signed_receipt") for v in out.values() if isinstance(v, dict) and "valid_signed_receipt" in v)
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
    live_first = None
    for step, name, worker, test_cmd, evidence in STEPS:
        if step == 1:
            rec = run_step(step, name, worker, test_cmd, evidence)
            live_first = _live_gateway_header_check()
            rec["live_gateway_check"] = live_first
            rec["checks"]["live_header_present_both"] = bool(live_first.get("live_header_deployed"))
            rec["checks"]["live_signed_receipt_fields_valid_and_replayable_both"] = bool(live_first.get("live_receipts_valid_and_replayable"))
            gate1 = rec["status"] == "PASS" and bool(live_first.get("live_receipts_valid_and_replayable"))
            if rec["status"] == "PASS" and live_first.get("live_receipts_valid_and_replayable"):
                rec["reason"] = ("signed hr1 three-field receipts (payment, verification, slot, f, body commitment) with valid HMAC verified live on both gateways; "
                                 "Gate 5 remains blocked until /v1/models is gated on manifest(slot)")
            elif rec["status"] == "PASS" and not live_first.get("live_receipts_valid_and_replayable"):
                rec["status"] = "HEADER_ONLY" if live_first.get("live_header_deployed") else "BLOCKED"
                rec["reason"] = ("header present but signed receipt fields/HMAC/body commitment invalid; signed three-field receipt required" if live_first.get("live_header_deployed") else
                                 "X-Holo-Receipt header absent on one or both live gateways")
            rec["gate1_named_checks_pass"] = bool(gate1)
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
        if step == 6:
            # Gate 6 was a cost measurement whose recommendation dropped the expert_hash header rule.
            w24j = WORK / "w24_expert_hash_header" / "results" / "pow_cost_measurement.json"
            rec = {"step": 6, "name": name, "worker": worker, "status": "MEASURED_DROPPED",
                   "reason": "measured: PoW mining-time Sybil cost only; expert_hash header rule dropped per measurement recommendation (not a PASS gate)"}
            if w24j.exists():
                try:
                    d = json.loads(w24j.read_text())
                    rec["measurement_decision"] = d.get("recommendation", {}).get("decision")
                    rec["measurement_note"] = d.get("recommendation", {}).get("reason") or "header rule dropped"
                except Exception as e:  # noqa: BLE001
                    rec["measurement_error"] = str(e)
            results.append(rec)
            prev_pass = False
            continue
        if step == 5:
            live5 = live_first if live_first is not None else _live_gateway_header_check()
            rec = run_step(step, name, worker, test_cmd, evidence)
            rec["live_gateway_check"] = live5
            rec["checks"]["live_signed_receipt_fields_valid_and_replayable_both"] = bool(live5.get("live_receipts_valid_and_replayable"))
            # manifest gating on live /v1/models requires live evidence file (not just local mock tests)
            mg = ROOT / "results" / "live_manifest_gating.json"
            rec["checks"]["live_manifest_gating_evidence"] = bool(mg.exists() and json.loads(mg.read_text()).get("all_checks_true"))
            if rec["status"] == "PASS" and not all(rec["checks"].values()):
                rec["status"] = "BLOCKED"
                rec["reason"] = ("manifest-gated /v1/models not live: signed hr1 receipts are live on both gateways, but /v1/models is not gated on manifest(slot); "
                                 "needs live_manifest_gating.json evidence")
            results.append(rec)
            prev_pass = rec["status"] == "PASS"
            continue
        if not prev_pass:
            rec = {"step": step, "name": name, "worker": worker, "status": "BLOCKED",
                   "reason": f"previous step (step {step-1}) not PASS"}
            results.append(rec)
            prev_pass = False
            continue
        rec = run_step(step, name, worker, test_cmd, evidence)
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
    out = {"gated_order": "REBUILD v0.2: step N starts only after step N-1 named check PASS; corrected 2026-12-17 for real signed receipt",
           "gate1_receipt_headers_pass": False,
           "gate1_receipt_headers_pass_local_demo": bool(gate1),
           "gate1_header_present_both": bool(live_gw.get("live_header_deployed")),
           "gate1_signed_receipt_fields_valid_and_replayable": bool(live_gw.get("live_receipts_valid_and_replayable")),
           "gate1_scope": ("signed hr1 three-field receipts (payment/verification/slot + f + body commitment + HMAC) verified live on both gateways; body commitment matches the served bytes. "
                           "Gate 5 remains blocked because /v1/models is not gated on manifest(slot)." if live_gw.get("live_receipts_valid_and_replayable") else
                           "HEADER PRESENT ONLY or invalid signed receipt; Gate 1 does not pass until signed three-field receipt fields/HMAC/body commitment validate."),
           "live_gateway_header_probe": live_gw,
           "gate5_status": "BLOCKED: header does not gate /v1/models on a manifest; requires signed replayable receipt + live manifest gating evidence",
           "spec_v019_gate1_note": "SPEC v0.19 15.1 requires a HoloIO-1 endpoint on holo-gw (named URL) returning signed receipt with model hash, slot, input hash, output hash, signature replayed on reference kernel; aichat out of scope. Current signed hr1 gateways provide signed payment/verification/slot/f/body commitment HMAC receipts, not yet the HoloIO-1 input/output replay endpoint.",
           "gate5_hard_condition": "step 5 cannot PASS until signed X-Holo-Receipt fields validate + replay on both gateways AND /v1/models is gated on manifest(slot) live",
           "gate6_status": "MEASURED_DROPPED: cost measurement dropped the expert_hash header rule (not a PASS gate)",
           "spec10_offline_first_test_harness_all_checks_true": spec10,
           "spec10_note": "separate offline prerequisite check; REBUILD order step 4 is FTL simulate-as-verify (not started until step 3 passes); SPEC 10 does not unlock FTL",
           "steps": results,
           "pass_count": sum(1 for r in results if r["status"] == "PASS")}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, indent=2))
    for r in results:
        print(f"STEP {r['step']}: {r['status']:7s} {r['name'][:65]} | {r.get('reason','')}")
    print("gate1_header_present:", out["gate1_header_present_both"], "gate1_signed_receipt_replayable:", out["gate1_signed_receipt_fields_valid_and_replayable"], "pass_count:", out["pass_count"], "->", OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
