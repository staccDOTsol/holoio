#!/usr/bin/env python3
"""CA3 live conformance: holo/cairn/1 signed JSON transport only, no proof-of-work, legacy qwg path rejected, HOLOIO stake-only tier interface."""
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


def raw(method, path, body=None, timeout=60):
    h = {"User-Agent": "holoio-ca3-conformance/1", "Accept": "application/json"}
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
        out.update({"ok": True, "body_ok": payload.get("body") == hashlib.sha256(rawb).hexdigest(), "slot": payload.get("slot"), "kid": kid})
    except Exception:
        pass
    return out


def main() -> int:
    ev = {"schema": "holoio/ca3-cairn-policy-conformance/1", "generated_unix": int(time.time()), "checks": {}, "details": {}}
    c = ev["checks"]
    pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())["public_key_hex"]))
    st, h, rawb = raw("GET", "/holoio/v1/cairns/policy")
    try:
        pol = json.loads(rawb) if st == 200 else {}
    except Exception:
        pol = {}
    rr = verify(h.get("x-holo-receipt"), rawb, pub)
    c["policy_endpoint_signed_holo_cairn_only_no_pow"] = bool(
        st == 200 and rr.get("ok") and rr.get("body_ok") and pol.get("schema") == "holoio/cairn-policy/1"
        and pol.get("accepted_schema") == "holo/cairn/1" and pol.get("legacy_qwg_pow_path") == "disabled"
        and pol.get("pow_bits_required") == 0 and pol.get("mining") is False and pol.get("transport_neutral") is True
    )
    c["sybil_resistance_declared_holoio_stake_only"] = bool(
        pol.get("sybil_resistance") == "holoio-stake-only" and isinstance(pol.get("stake_tier"), dict)
        and pol["stake_tier"].get("token") == "HOLOIO" and pol["stake_tier"].get("no_pow") is True
    )
    ev["details"]["policy"] = {"status": st, "receipt_ok": bool(rr.get("ok") and rr.get("body_ok")), "policy": pol}

    # state count before legacy rejection
    st0, h0, raw0 = raw("GET", "/holoio/v1/cairns/state")
    j0 = json.loads(raw0) if st0 == 200 else {}
    count_before = int(j0.get("post_count") or 0)
    key = Ed25519PrivateKey.from_private_bytes(hashlib.sha256(f"ca3-{time.time()}".encode()).digest())
    legacy_cairn = hc.sign_cairn({"schema": "qwg/cairn/1", "kind": "claim", "task": hashlib.sha256(b"ca3-legacy").hexdigest(),
                                  "prev": "0" * 64, "slot": int(time.time()), "body": hashlib.sha256(b"legacy-body").hexdigest(), "lease": 150}, key)
    st1, h1, raw1 = raw("POST", "/holoio/v1/cairns", legacy_cairn)
    try:
        j1 = json.loads(raw1) if st1 == 400 else {}
    except Exception:
        j1 = {}
    legacy_rejected = bool(st1 == 400 and j1.get("ok") is False and "legacy qwg/cairn/1" in str(j1.get("error") or "").lower() and "disabled" in str(j1.get("error") or "").lower())
    c["legacy_qwg_signed_cairn_rejected_400"] = legacy_rejected
    ev["details"]["legacy_signed"] = {"status": st1, "response": raw1[:300].decode("utf-8", "replace")}
    # legacy PoW post shape rejected too
    st_lp, _, raw_lp = raw("POST", "/holoio/v1/cairns", {"post": {"text": json.dumps(legacy_cairn), "author": "x", "nonce": 0}, "bits": 8})
    try:
        jlp = json.loads(raw_lp) if st_lp == 400 else {}
    except Exception:
        jlp = {}
    c["legacy_pow_post_shape_rejected_400"] = bool(st_lp == 400 and jlp.get("ok") is False and "disabled" in str(jlp.get("error") or "").lower())
    ev["details"]["legacy_pow_post"] = {"status": st_lp, "response": raw_lp[:240].decode("utf-8", "replace")}

    task = hashlib.sha256(f"ca3-holo-{time.time()}".encode()).hexdigest()
    holo = hc.sign_cairn({"schema": "holo/cairn/1", "kind": "claim", "task": task, "prev": "0" * 64,
                          "slot": int(time.time()), "body": hashlib.sha256(b"ca3-holo-body").hexdigest(), "lease": 150}, key)
    st2, h2, raw2 = raw("POST", "/holoio/v1/cairns", holo)
    try:
        j2 = json.loads(raw2) if st2 == 200 else {}
    except Exception:
        j2 = {}
    rr2 = verify(h2.get("x-holo-receipt"), raw2, pub)
    c["holo_cairn_signed_json_accepted_no_pow_with_receipt"] = bool(
        st2 == 200 and j2.get("ok") is True and j2.get("schema") == "holo/cairn/1" and j2.get("pow_bits_required") == 0
        and rr2.get("ok") and rr2.get("body_ok") and (j2.get("task_state") or {}).get("status") == "claimed"
    )
    st3, h3, raw3 = raw("GET", "/holoio/v1/cairns/state")
    try:
        js = json.loads(raw3) if st3 == 200 else {}
    except Exception:
        js = {}
    rr3 = verify(h3.get("x-holo-receipt"), raw3, pub)
    count_after = int(js.get("post_count") or 0)
    c["state_policy_and_counts_consistent"] = bool(
        st3 == 200 and rr3.get("ok") and rr3.get("body_ok") and count_after == count_before + 1
        and js.get("legacy_qwg_pow_path") == "disabled" and js.get("accepted_schema") == "holo/cairn/1"
        and (js.get("tasks") or {}).get(task, {}).get("status") == "claimed"
    )
    ev["details"]["holo_submit"] = {"status": st2, "receipt_ok": bool(rr2.get("ok") and rr2.get("body_ok")), "task_status": (j2.get("task_state") or {}).get("status"), "pow_bits_required": j2.get("pow_bits_required")}
    ev["details"]["state"] = {"status": st3, "receipt_ok": bool(rr3.get("ok") and rr3.get("body_ok")), "count_before": count_before, "count_after": count_after, "legacy_qwg_pow_path": js.get("legacy_qwg_pow_path"), "accepted_schema": js.get("accepted_schema"), "task_hash": task}
    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "ca3_cairn_policy_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all_checks_true": ev["all_checks_true"]}, indent=2))
    print(json.dumps(ev["details"], indent=1)[:1500])
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
