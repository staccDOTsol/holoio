#!/usr/bin/env python3
"""CN5 live nondeterminism conformance: verifier score/eval-set/tolerance band median of k over holo/cairn/1 + live reference-kernel logit challenge."""
from __future__ import annotations

import base64
import hashlib
import json
import pathlib
import time
import urllib.error
import urllib.request

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

ROOT = pathlib.Path(__file__).resolve().parents[1]
import sys
sys.path.insert(0, str(ROOT))
from swarm import holo_cairn as hc  # noqa: E402

BASE = "https://rpc.holosol.xyz"
PAD = lambda x: x + "=" * (-len(x) % 4)  # noqa: E731
ARTIFACT = "a360f456c66e6d38fa5c0b4e7674cba044a4601907c5f027d7b5f8fef6c4c3b4"


def raw(method, path, body=None, timeout=60):
    h = {"User-Agent": "holoio-cn5-conformance/1", "Accept": "application/json"}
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
        out["reason"] = "missing or not hr1"
        return out
    try:
        _, kid, pb64, sb64 = hdr.split(".")
        payload = json.loads(base64.urlsafe_b64decode(PAD(pb64)))
        sig = base64.urlsafe_b64decode(PAD(sb64))
        pub.verify(sig, f"hr1.{kid}.{pb64}".encode("ascii"))
        out.update({"ok": True, "kid": kid, "sig_len": len(sig), "body_ok": payload.get("body") == hashlib.sha256(rawb).hexdigest(), "slot": payload.get("slot"), "f": payload.get("f")})
    except Exception as e:
        out["reason"] = f"{type(e).__name__}: {str(e)[:120]}"
    return out


def main() -> int:
    ev = {"schema": "holoio/cn5-nondeterminism-conformance/1", "generated_unix": int(time.time()), "checks": {}, "details": {}}
    c = ev["checks"]
    pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())["public_key_hex"]))
    # get live finalized slot from challenge-free RPC
    try:
        req = urllib.request.Request("https://api.mainnet-beta.solana.com", data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "getSlot", "params": [{"commitment": "finalized"}]}).encode(), headers={"Content-Type": "application/json", "User-Agent": "holoio-cn5/1"})
        with urllib.request.urlopen(req, timeout=8) as r:
            slot0 = int(json.loads(r.read())["result"])
    except Exception:
        slot0 = int(time.time())
    def key(seed):
        return Ed25519PrivateKey.from_private_bytes(hashlib.sha256(seed.encode()).digest())
    worker = key(f"cn5-worker-{slot0}")
    verifiers = [key(f"cn5-verifier-{i}-{slot0}") for i in range(3)]
    task = hashlib.sha256(f"cn5-task-{slot0}-{time.time()}".encode()).hexdigest()
    ev_set = hashlib.sha256(f"cn5-eval-set-{task}".encode()).hexdigest()
    claim = hc.sign_cairn({"schema": "holo/cairn/1", "kind": "claim", "task": task, "prev": "0" * 64, "slot": slot0, "body": hashlib.sha256(b"cn5-claim").hexdigest(), "lease": 150}, worker)
    result = hc.sign_cairn({"schema": "holo/cairn/1", "kind": "result", "task": task, "prev": hc.cairn_hash(claim), "slot": slot0 + 1, "body": hashlib.sha256(b"cn5-result").hexdigest(), "score": 0.94, "eval_set_hash": ev_set}, worker)
    scores = [0.90, 0.94, 0.98]
    band = 0.05
    posts = [("claim", claim)]
    prev = hc.cairn_hash(result)
    verify_posts = []
    for i, (vk, sc) in enumerate(zip(verifiers, scores)):
        v = hc.sign_cairn({"schema": "holo/cairn/1", "kind": "verify", "task": task, "prev": prev, "slot": slot0 + 2 + i, "body": hashlib.sha256(f"cn5-verify-{i}".encode()).hexdigest(), "score": sc, "eval_set_hash": ev_set, "tolerance_band": band}, vk)
        verify_posts.append(v)
    posts += [("result", result)] + [("verify", v) for v in verify_posts]
    responses = []
    ok_posts = True
    for kind, post in posts:
        st, h, rawb = raw("POST", "/holoio/v1/cairns", post)
        try:
            j = json.loads(rawb) if st == 200 else {}
        except Exception:
            j = {}
        rr = verify(h.get("x-holo-receipt"), rawb, pub)
        good = bool(st == 200 and j.get("ok") is True and j.get("schema") == "holo/cairn/1" and j.get("pow_bits_required") == 0 and rr.get("ok") and rr.get("body_ok"))
        ok_posts = ok_posts and good
        responses.append({"kind": kind, "status": st, "ok": j.get("ok"), "schema": j.get("schema"), "pow_bits_required": j.get("pow_bits_required"), "task_status": (j.get("task_state") or {}).get("status"), "receipt_ok": bool(rr.get("ok") and rr.get("body_ok"))})
    c["live_holo_cairn_claim_result_three_verify_posts_accepted_no_pow"] = ok_posts

    st, h, rawb = raw("GET", "/holoio/v1/cairns/state")
    try:
        state = json.loads(rawb) if st == 200 else {}
    except Exception:
        state = {}
    rr = verify(h.get("x-holo-receipt"), rawb, pub)
    t = (state.get("tasks") or {}).get(task) or {}
    details = t.get("result_verifications") or []
    median_ok = bool(st == 200 and int(t.get("verifier_count") or 0) == 3 and abs(float(t.get("median_score") or -1) - 0.94) < 1e-9 and t.get("tolerance_band_max") == band and t.get("tolerance_ok") is True and t.get("eval_set_hashes") == [ev_set])
    c["live_state_reports_median_three_verifiers_eval_set_and_tolerance"] = bool(median_ok and t.get("status") == "verified_unconfirmed" and t.get("canonical") is False and rr.get("ok") and rr.get("body_ok"))
    # verify per-verifier tolerance details
    vd = (details[-1].get("verify_details") if details else []) or []
    detail_ok = bool(len(vd) == 3 and sorted(round(float(x.get("score")), 2) for x in vd) == scores and all(x.get("within_tolerance") is True for x in vd) and len({x.get("verifier") for x in vd}) == 3 and all(x.get("eval_set_hash") == ev_set for x in vd))
    c["per_verifier_scores_eval_set_and_tolerance_details_present"] = detail_ok
    ev["details"]["task"] = {"task_hash": task, "slot": slot0, "posts": responses, "state": {"status": t.get("status"), "median_score": t.get("median_score"), "verifier_count": t.get("verifier_count"), "eval_set_hashes": t.get("eval_set_hashes"), "tolerance_band_max": t.get("tolerance_band_max"), "tolerance_ok": t.get("tolerance_ok"), "verify_details": vd}}

    # Live reference-kernel logit challenge
    st, h, rawb = raw("POST", "/holoio/v1/onnx/challenge", {})
    try:
        ch = json.loads(rawb) if st == 200 else {}
    except Exception:
        ch = {}
    rr = verify(h.get("x-holo-receipt"), rawb, pub)
    challenge_ok = bool(st == 200 and ch.get("ok") is True and ch.get("schema") == "holoio/weight-challenge/1" and ch.get("artifact_sha256") == ARTIFACT and rr.get("ok") and rr.get("body_ok"))
    st2, h2, rawb2 = raw("POST", "/holoio/v1/onnx/challenge/verify", {"challenge": ch})
    try:
        vr = json.loads(rawb2) if st2 == 200 else {}
    except Exception:
        vr = {}
    rr2 = verify(h2.get("x-holo-receipt"), rawb2, pub)
    verify_ok = bool(st2 == 200 and vr.get("match") is True and vr.get("expected_hash") == ch.get("challenge_hash") and rr2.get("ok") and rr2.get("body_ok"))
    c["live_pinned_reference_kernel_logit_challenge_and_verify"] = bool(challenge_ok and verify_ok)
    ev["details"]["reference_kernel_challenge"] = {"status": st, "schema": ch.get("schema"), "artifact_sha256": ch.get("artifact_sha256"), "challenge_hash": ch.get("challenge_hash"), "verify_match": vr.get("match"), "receipt_ok": bool(rr.get("ok") and rr.get("body_ok")), "verify_receipt_ok": bool(rr2.get("ok") and rr2.get("body_ok"))}

    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "cn5_nondeterminism_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all_checks_true": ev["all_checks_true"]}, indent=2))
    print(json.dumps(ev["details"], indent=1)[:1600])
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
