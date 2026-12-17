#!/usr/bin/env python3
"""CA5 live conformance: claim lease -> result -> f-assigned verifier (not worker/owner) verify -> trust/training movement; retract slash."""
from __future__ import annotations

import base64
import hashlib
import json
import pathlib
import sys
import time
import urllib.error
import urllib.request

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from swarm import holo_cairn as hc  # noqa: E402

BASE = "https://rpc.holosol.xyz"
PAD = lambda x: x + "=" * (-len(x) % 4)  # noqa: E731
VERIFIER_SEEDS = ["holoio-ca5-verifier-1", "holoio-ca5-verifier-2"]


def raw(method, path, body=None, timeout=60):
    h = {"User-Agent": "holoio-ca5-conformance/1", "Accept": "application/json"}
    data = None
    if body is not None:
        h["Content-Type"] = "application/json"
        data = json.dumps(body).encode()
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()
    except Exception as e:
        return 0, {}, str(e).encode()


def verify(hdr, rawb, pub):
    out = {"ok": False}
    if not hdr or not hdr.startswith("hr1."):
        return out
    try:
        _, kid, pb64, sb64 = hdr.split(".")
        payload = json.loads(base64.urlsafe_b64decode(PAD(pb64)))
        sig = base64.urlsafe_b64decode(PAD(sb64))
        pub.verify(sig, f"hr1.{kid}.{pb64}".encode("ascii"))
        out.update({"ok": True, "body_ok": payload.get("body") == hashlib.sha256(rawb).hexdigest(), "kid": kid, "slot": payload.get("slot")})
    except Exception:
        pass
    return out


def key(seed):
    return Ed25519PrivateKey.from_private_bytes(hashlib.sha256(seed.encode()).digest())


def pubhex(sk):
    from cryptography.hazmat.primitives import serialization
    return sk.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()


def main() -> int:
    ev = {"schema": "holoio/ca5-verifier-flow-conformance/1", "generated_unix": int(time.time()), "checks": {}, "details": {}}
    c = ev["checks"]
    pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())["public_key_hex"]))

    # 1) verifier pool endpoint
    st, h, rawb = raw("GET", "/holoio/v1/cairns/verifiers")
    try: vp = json.loads(rawb) if st == 200 else {}
    except Exception: vp = {}
    rr = verify(h.get("x-holo-receipt"), rawb, pub)
    verifier_sks = [key(s) for s in VERIFIER_SEEDS]
    verifier_pubs = sorted(pubhex(sk) for sk in verifier_sks)
    c["verifiers_endpoint_lists_configured_pool_and_rule"] = bool(
        st == 200 and rr.get("ok") and rr.get("body_ok") and vp.get("schema") == "holoio/cairn-verifiers/1"
        and vp.get("verifier_pool") == verifier_pubs and "f-assign" in str(vp.get("assignment_rule") or "")
    )
    ev["details"]["verifier_pool"] = {"status": st, "pool": vp.get("verifier_pool"), "rule": vp.get("assignment_rule")}

    # baseline state/trust
    st0, h0, raw0 = raw("GET", "/holoio/v1/cairns/state")
    j0 = json.loads(raw0) if st0 == 200 else {}
    rr0 = verify(h0.get("x-holo-receipt"), raw0, pub)
    baseline_trust = j0.get("trust") or {}
    baseline_verifiers = dict(baseline_trust.get("verifiers") or {})
    baseline_workers = dict(baseline_trust.get("workers") or {})
    c["state_initial_signed"] = bool(st0 == 200 and rr0.get("ok") and rr0.get("body_ok"))

    worker_sk = key(f"holoio-ca5-worker-{time.time()}")
    worker_pub = pubhex(worker_sk)
    task = hashlib.sha256(f"ca5-task-{time.time()}".encode()).hexdigest()
    slot0 = int(time.time())
    claim = hc.sign_cairn({"schema": "holo/cairn/1", "kind": "claim", "task": task, "prev": "0" * 64,
                           "slot": slot0, "body": hashlib.sha256(b"ca5-claim").hexdigest(), "lease": 150}, worker_sk)
    claim_hash = hc.cairn_hash(claim)
    result = hc.sign_cairn({"schema": "holo/cairn/1", "kind": "result", "task": task, "prev": claim_hash,
                            "slot": slot0 + 1, "body": hashlib.sha256(b"ca5-result").hexdigest(),
                            "score": 0.93, "eval_set_hash": hashlib.sha256(b"ca5-eval").hexdigest()}, worker_sk)
    result_hash = hc.cairn_hash(result)

    def post(cairn):
        st_, h_, raw_ = raw("POST", "/holoio/v1/cairns", cairn)
        try: j_ = json.loads(raw_) if st_ == 200 else {}
        except Exception: j_ = {}
        return st_, h_, raw_, j_, verify(h_.get("x-holo-receipt"), raw_, pub)

    # 2) claim
    st1, h1, raw1, j1, rr1 = post(claim)
    ts_claim = j1.get("task_state") or {}
    c["claim_lease_accepted_no_trust_movement"] = bool(
        st1 == 200 and j1.get("ok") is True and ts_claim.get("status") == "claimed" and ts_claim.get("trust_moved") is False
        and ts_claim.get("training_eligible") is False and rr1.get("ok") and rr1.get("body_ok")
    )
    # 3) result -> f-assigned verifier
    st2, h2, raw2, j2, rr2 = post(result)
    ts_res = j2.get("task_state") or {}
    assigned = ts_res.get("assigned_verifier")
    assignment = ts_res.get("assignment") or {}
    seed_expected = hashlib.sha256(f"holoio/f-assign/1|{slot0 + 1}|{task}|{result_hash}".encode()).hexdigest()
    pool_eligible = [p for p in verifier_pubs if p != worker_pub]
    idx_expected = int(seed_expected, 16) % len(pool_eligible)
    assigned_expected = pool_eligible[idx_expected]
    c["result_submit_assigns_verifier_deterministically_excluding_worker"] = bool(
        st2 == 200 and j2.get("ok") is True and ts_res.get("status") == "result_submitted" and assigned == assigned_expected and assigned != worker_pub
        and assignment.get("seed_sha256") == seed_expected and assignment.get("rule", "").startswith("f_assign")
        and assignment.get("eligible_pool") == pool_eligible and ts_res.get("trust_moved") is False and ts_res.get("training_eligible") is False
    )
    ev["details"]["assignment"] = {"assigned": assigned, "expected": assigned_expected, "worker": worker_pub, "seed_expected": seed_expected, "assignment": assignment}

    # 4) non-assigned verifier verify -> ignored, no trust movement
    other_pub = verifier_pubs[0] if verifier_pubs[1] == assigned else verifier_pubs[1]
    other_sk = next(sk for sk in verifier_sks if pubhex(sk) == other_pub)
    wrong_verify = hc.sign_cairn({"schema": "holo/cairn/1", "kind": "verify", "task": task, "prev": result_hash,
                                  "slot": slot0 + 2, "body": hashlib.sha256(b"ca5-wrong-verify").hexdigest(),
                                  "score": 0.50, "eval_set_hash": hashlib.sha256(b"ca5-eval").hexdigest(), "tolerance_band": 0.05}, other_sk)
    st3, h3, raw3, j3, rr3 = post(wrong_verify)
    ts_wrong = j3.get("task_state") or {}
    c["non_assigned_verifier_verify_ignored_no_trust_movement"] = bool(
        st3 == 200 and j3.get("ok") is True and ts_wrong.get("verify_hashes_assigned") == [] and len(ts_wrong.get("verify_hashes_ignored") or []) == 1
        and ts_wrong.get("trust_moved") is False and ts_wrong.get("training_eligible") is False and ts_wrong.get("status") in ("verify_unassigned_ignored", "self_verify_only")
    )
    ev["details"]["unassigned_verify"] = {"verifier": other_pub, "status": ts_wrong.get("status"), "assigned": ts_wrong.get("verify_hashes_assigned"), "ignored": ts_wrong.get("verify_hashes_ignored")}

    # 5) assigned verifier verify -> trust/training movement
    assigned_sk = next(sk for sk in verifier_sks if pubhex(sk) == assigned)
    good_verify = hc.sign_cairn({"schema": "holo/cairn/1", "kind": "verify", "task": task, "prev": result_hash,
                                 "slot": slot0 + 3, "body": hashlib.sha256(b"ca5-good-verify").hexdigest(),
                                 "score": 0.93, "eval_set_hash": hashlib.sha256(b"ca5-eval").hexdigest(), "tolerance_band": 0.05}, assigned_sk)
    good_hash = hc.cairn_hash(good_verify)
    st4, h4, raw4, j4, rr4 = post(good_verify)
    ts_good = j4.get("task_state") or {}
    c["assigned_verifier_verify_moves_trust_and_training"] = bool(
        st4 == 200 and j4.get("ok") is True and ts_good.get("status") == "verified_unconfirmed" and ts_good.get("trust_moved") is True
        and ts_good.get("training_eligible") is True and good_hash in (ts_good.get("verify_hashes_assigned") or [])
        and any(e.get("result") == result_hash and e.get("verifier") == assigned for e in (ts_good.get("trust_events") or []))
    )
    ev["details"]["assigned_verify"] = {"verifier": assigned, "status": ts_good.get("status"), "trust_moved": ts_good.get("trust_moved"), "training_eligible": ts_good.get("training_eligible"), "events": ts_good.get("trust_events")}
    # state after verify trust ledger
    st5, h5, raw5 = raw("GET", "/holoio/v1/cairns/state")
    j5 = json.loads(raw5) if st5 == 200 else {}
    trust_after = j5.get("trust") or {}
    c["state_trust_ledger_incremented_on_assigned_verify"] = bool(
        st5 == 200 and (trust_after.get("verifiers") or {}).get(assigned, 0) == baseline_verifiers.get(assigned, 0) + 1
        and (trust_after.get("workers") or {}).get(worker_pub, 0) == baseline_workers.get(worker_pub, 0) + 1
        and result_hash in (trust_after.get("training_results") or [])
    )
    ev["details"]["trust_after_verify"] = {"verifier_delta": (trust_after.get("verifiers") or {}).get(assigned, 0) - baseline_verifiers.get(assigned, 0), "worker_delta": (trust_after.get("workers") or {}).get(worker_pub, 0) - baseline_workers.get(worker_pub, 0), "training_has_result": result_hash in (trust_after.get("training_results") or [])}

    # 6) retract -> slash reverses trust/training
    retract = hc.sign_cairn({"schema": "holo/cairn/1", "kind": "retract", "task": task, "prev": result_hash,
                             "slot": slot0 + 4, "body": hashlib.sha256(b"ca5-retract").hexdigest()}, worker_sk)
    st6, h6, raw6, j6, rr6 = post(retract)
    ts_ret = j6.get("task_state") or {}
    c["retract_slashes_result_and_removes_training_eligibility"] = bool(
        st6 == 200 and j6.get("ok") is True and ts_ret.get("status") == "retracted_slashed" and ts_ret.get("retracted") is True
        and ts_ret.get("slashed") is True and ts_ret.get("training_eligible") is False and len(ts_ret.get("slash_events") or []) >= 1
    )
    st7, h7, raw7 = raw("GET", "/holoio/v1/cairns/state")
    j7 = json.loads(raw7) if st7 == 200 else {}
    rr7 = verify(h7.get("x-holo-receipt"), raw7, pub)
    trust_final = j7.get("trust") or {}
    c["retract_slash_restores_trust_and_state_receipt_valid"] = bool(
        st7 == 200 and rr7.get("ok") and rr7.get("body_ok")
        and (trust_final.get("verifiers") or {}).get(assigned, 0) == baseline_verifiers.get(assigned, 0)
        and (trust_final.get("workers") or {}).get(worker_pub, 0) == baseline_workers.get(worker_pub, 0)
        and result_hash not in (trust_final.get("training_results") or [])
        and any(e.get("kind") == "retract_slash" and e.get("result") == result_hash for e in (trust_final.get("events") or []))
    )
    ev["details"]["retract"] = {"status": ts_ret.get("status"), "retracted": ts_ret.get("retracted"), "slashed": ts_ret.get("slashed"), "slash_events": ts_ret.get("slash_events")}
    ev["details"]["task"] = {"task_hash": task, "result_hash": result_hash, "worker": worker_pub, "assigned_verifier": assigned}
    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "ca5_verifier_flow_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all_checks_true": ev["all_checks_true"]}, indent=2))
    print(json.dumps(ev["details"], indent=1)[:2000])
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
