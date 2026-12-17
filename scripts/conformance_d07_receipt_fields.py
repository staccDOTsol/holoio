#!/usr/bin/env python3
"""D07 / CN7 routed-call receipt fields conformance: manifest_slot, f_version, seed, trace_root in signed hr1 receipts."""
from __future__ import annotations

import base64
import hashlib
import json
import pathlib
import time
import urllib.error
import urllib.request

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

ROOT = pathlib.Path(__file__).resolve().parents[1]
KEY = pathlib.Path("/tmp/recovered_key.txt").read_text().strip()
BASE = "https://rpc.holosol.xyz"
PUB = Ed25519PublicKey.from_public_bytes(bytes.fromhex(json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())["public_key_hex"]))


def canon(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def raw(method: str, path: str, body=None, headers=None):
    h = {"User-Agent": "holoio-d07-conformance/1", "Accept": "application/json"}
    if body is not None:
        h["Content-Type"] = "application/json"
    if headers:
        h.update(headers)
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode() if body is not None else None, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()


def parse_hr1(hdr: str | None):
    if not hdr or not hdr.startswith("hr1."):
        return None, None
    try:
        _, kid, pb64, sb64 = hdr.split(".")
        pad = lambda x: x + "=" * (-len(x) % 4)  # noqa: E731
        PUB.verify(base64.urlsafe_b64decode(pad(sb64)), f"hr1.{kid}.{pb64}".encode())
        rc = json.loads(base64.urlsafe_b64decode(pad(pb64)))
        return rc, kid
    except Exception:
        return None, None


def verify_fields(rc, kid, rawb) -> dict:
    if not rc:
        return {"ok": False, "error": "no rc"}
    body_ok = rc.get("body") == hashlib.sha256(rawb).hexdigest() and rc.get("slot", 0) > 0
    expected_trace = hashlib.sha256(canon({
        "f": rc.get("f_version"), "input_sha": rc.get("input_sha"), "manifest_slot": rc.get("manifest_slot"),
        "model_sha": rc.get("model_sha"), "output_sha": rc.get("output_sha"), "seed": rc.get("seed"), "slot": rc.get("slot"),
    })).hexdigest()
    return {
        "ok": bool(body_ok and rc.get("f_version") == "holo-f/1" and rc.get("f") == "holo-f/1" and isinstance(rc.get("manifest_slot"), int) and rc["manifest_slot"] > 0
                 and isinstance(rc.get("seed"), int) and rc.get("trace_root") == expected_trace and len(str(rc.get("trace_root"))) == 64),
        "body_ok": body_ok, "manifest_slot": rc.get("manifest_slot"), "f_version": rc.get("f_version"), "seed": rc.get("seed"), "trace_root": rc.get("trace_root"),
        "trace_root_matches": rc.get("trace_root") == expected_trace, "kid": kid,
    }


def main() -> int:
    ev = {"schema": "holoio/d07-receipt-fields-conformance/1", "generated_unix": int(time.time()), "checks": {}, "details": {}}
    c = ev["checks"]
    st, h, rawb = raw("GET", "/holoio/v1/manifest")
    man = json.loads(rawb) if st == 200 else []
    slots = [int(x["manifest_slot"]) for x in (man.get("data") or []) if isinstance(x, dict) and x.get("manifest_slot") is not None]
    live_slot = max(slots) if slots else None
    ev["details"]["live_manifest_slot"] = live_slot

    # routed chat call with explicit seed
    body = {"model": "holowire-qwen3.5-9b", "messages": [{"role": "user", "content": "Reply with one word: hello"}], "max_tokens": 8, "seed": 8601}
    st, h, rawb = raw("POST", "/v1/chat/completions", body, {"Authorization": "Bearer " + KEY})
    rc, kid = parse_hr1(h.get("x-holo-receipt"))
    vf = verify_fields(rc, kid, rawb)
    ev["details"]["chat_receipt"] = {"status": st, "receipt_fields": vf, "raw_fields": {k: (rc or {}).get(k) for k in ("manifest_slot", "f_version", "seed", "trace_root", "slot", "kind")}}
    c["chat_receipt_has_manifest_slot"] = st == 200 and vf.get("ok") is True and vf.get("manifest_slot") == live_slot
    c["chat_receipt_seed_explicit"] = st == 200 and vf.get("seed") == 8601
    c["chat_receipt_trace_root_recomputes"] = vf.get("trace_root_matches") is True

    # embeddings (non-upstream-shaped signed route) default seed derived from input_sha
    st2, h2, rawb2 = raw("POST", "/v1/embeddings", {"model": "holoio-embed-hash-256", "input": ["d07 seed derivation test"], "dimensions": 32}, {"Authorization": "Bearer " + KEY})
    rc2, kid2 = parse_hr1(h2.get("x-holo-receipt"))
    vf2 = verify_fields(rc2, kid2, rawb2)
    expected_seed = int(str((rc2 or {}).get("input_sha"))[:8], 16) if rc2 and rc2.get("input_sha") else None
    ev["details"]["embeddings_receipt"] = {"status": st2, "receipt_fields": vf2, "expected_default_seed": expected_seed}
    c["embeddings_receipt_fields"] = st2 == 200 and vf2.get("ok") is True and vf2.get("manifest_slot") == live_slot and vf2.get("seed") == expected_seed

    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "d07_receipt_fields_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all": ev["all_checks_true"], "passed": sum(1 for v in c.values() if v), "total": len(c)}, indent=2))
    print(json.dumps(ev["details"], indent=1)[:1400])
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
