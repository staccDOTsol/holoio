#!/usr/bin/env python3
"""HoloIO ONNX export/serving conformance against https://rpc.holosol.xyz/holoio/v1/onnx/*."""
from __future__ import annotations

import base64
import hashlib
import json
import pathlib
import sys
import time
import urllib.error
import urllib.request

import numpy as np
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

ROOT = pathlib.Path(__file__).resolve().parents[1]
BASE = "https://rpc.holosol.xyz"
PUB = Ed25519PublicKey.from_public_bytes(bytes.fromhex(json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())["public_key_hex"]))


def raw(method: str, path: str, body=None):
    h = {"User-Agent": "holoio-onnx-conformance/1", "Accept": "application/json"}
    if body is not None:
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode() if body is not None else None, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()


def verify(hdr: str | None, rawb: bytes) -> bool:
    if not hdr or not hdr.startswith("hr1."):
        return False
    try:
        _, kid, pb64, sb64 = hdr.split(".")
        pad = lambda x: x + "=" * (-len(x) % 4)  # noqa: E731
        PUB.verify(base64.urlsafe_b64decode(pad(sb64)), f"hr1.{kid}.{pb64}".encode())
        rc = json.loads(base64.urlsafe_b64decode(pad(pb64)))
        return rc.get("body") == hashlib.sha256(rawb).hexdigest() and rc.get("slot", 0) > 0
    except Exception:
        return False


def main() -> int:
    ev = {"schema": "holoio/onnx-conformance/1", "generated_unix": int(time.time()), "checks": {}, "details": {}}
    c = ev["checks"]
    local_manifest = json.loads((ROOT / "results" / "holoio1_onnx_manifest.json").read_text())
    onnx_path = ROOT / "artifacts" / "holoio1.onnx"
    local_sha = hashlib.sha256(onnx_path.read_bytes()).hexdigest()

    st, h, rawb = raw("GET", "/holoio/v1/onnx/manifest")
    man = json.loads(rawb) if st == 200 else {}
    ev["details"]["manifest"] = {"status": st, "onnx_sha256": man.get("onnx_sha256"), "onnx_bytes": man.get("onnx_bytes"), "opset": man.get("opset"), "runtime": man.get("runtime_live"), "receipt": verify(h.get("x-holo-receipt"), rawb)}
    c["onnx_manifest_live"] = st == 200 and man.get("model") == "HoloIO-1" and man.get("format") == "onnx" and man.get("opset") == 18
    c["onnx_artifact_sha256_matches"] = man.get("onnx_sha256") == local_manifest.get("onnx_sha256") == local_sha and man.get("onnx_bytes") == onnx_path.stat().st_size
    c["onnx_manifest_receipt"] = verify(h.get("x-holo-receipt"), rawb)
    c["onnx_manifest_parity_all_ok"] = bool(man.get("all_checks_true")) and all(p.get("ok") and p.get("argmax_match_all") for p in (man.get("parity") or [])) and len(man.get("parity") or []) >= 5
    c["onnx_manifest_shapes"] = (man.get("inputs") or [{}])[0].get("name") == "ids" and (man.get("outputs") or [{}])[0].get("shape") == ["T", 272]

    # local numpy reference
    sys.path.insert(0, str(ROOT / "hf_upload" / "HoloIO-1" / "code"))
    from holoio.model_np import NumpyByteLlama  # noqa: E402
    ref_model, _ = NumpyByteLlama.from_checkpoint(str(ROOT / "hf_upload" / "HoloIO-1" / "model.safetensors"))
    rng = np.random.default_rng(424242)
    cases = [([259] + list(b"holoio")), [int(x) for x in rng.integers(0, 256, size=32)], [int(x) for x in rng.integers(0, 256, size=128)]]
    run_details = []
    ok_parity = True
    ok_receipt = True
    ok_sha = True
    for ids in cases:
        st, h, rawb = raw("POST", "/holoio/v1/onnx/run", {"ids": ids})
        try:
            j = json.loads(rawb)
        except Exception:
            j = {}
        rec = verify(h.get("x-holo-receipt"), rawb)
        last = j.get("last_logits") or []
        ref = ref_model.forward(np.array(ids, dtype=np.int64))[-1].astype(np.float64)
        max_abs = float(np.max(np.abs(np.array(last, dtype=np.float64) - ref))) if len(last) == 272 else 999.0
        argmax_ok = bool(last) and int(np.argmax(last)) == int(np.argmax(ref)) == j.get("argmax_last")
        top5_ok = [x.get("id") for x in (j.get("top5_last") or [])] == [int(i) for i in np.argsort(-ref)[:5]]
        sha_ok = j.get("logits_sha256") == hashlib.sha256(json.dumps(last, separators=(",", ":")).encode()).hexdigest()
        ok_parity = ok_parity and st == 200 and len(last) == 272 and max_abs < 1e-3 and argmax_ok and top5_ok
        ok_receipt = ok_receipt and rec
        ok_sha = ok_sha and sha_ok
        run_details.append({"len": len(ids), "status": st, "max_abs_diff": round(max_abs, 8), "argmax": j.get("argmax_last"), "argmax_ok": argmax_ok, "top5_ok": top5_ok, "sha_ok": sha_ok, "run_ms": j.get("run_ms"), "receipt": rec})
    ev["details"]["runs"] = run_details
    c["onnx_run_parity_vs_numpy"] = ok_parity
    c["onnx_run_receipts"] = ok_receipt
    c["onnx_run_logits_sha256"] = ok_sha

    # determinism same input twice
    ids = cases[1]
    st1, h1, raw1 = raw("POST", "/holoio/v1/onnx/run", {"ids": ids})
    st2, h2, raw2 = raw("POST", "/holoio/v1/onnx/run", {"ids": ids})
    j1, j2 = json.loads(raw1), json.loads(raw2)
    ev["details"]["determinism"] = {"same_last_logits": j1.get("last_logits") == j2.get("last_logits"), "same_sha": j1.get("logits_sha256") == j2.get("logits_sha256"), "receipts": verify(h1.get("x-holo-receipt"), raw1) and verify(h2.get("x-holo-receipt"), raw2)}
    c["onnx_run_deterministic"] = st1 == 200 and st2 == 200 and j1.get("last_logits") == j2.get("last_logits") and j1.get("logits_sha256") == j2.get("logits_sha256") and ev["details"]["determinism"]["receipts"]

    # error shapes
    errs = {}
    for name, body in (("empty", {"ids": []}), ("too_long", {"ids": [1] * 129}), ("out_of_range", {"ids": [999]}), ("not_int", {"ids": ["a"]})):
        st, h, rawb = raw("POST", "/holoio/v1/onnx/run", body)
        errs[name] = st
    ev["details"]["errors"] = errs
    c["onnx_run_validation_400"] = all(v == 400 for v in errs.values()) and len(errs) == 4

    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "onnx_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all": ev["all_checks_true"], "passed": sum(1 for v in c.values() if v), "total": len(c)}, indent=2))
    print(json.dumps({"manifest": ev["details"]["manifest"], "runs": run_details}, indent=1)[:1400])
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
