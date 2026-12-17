#!/usr/bin/env python3
"""M09 conformance: abliterated default base + rank-1 adapter artifact + receipts name base and adapter + quantized bases rejected."""
from __future__ import annotations

import base64
import hashlib
import json
import pathlib
import re
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

ROOT = pathlib.Path(__file__).resolve().parents[1]
KEY = pathlib.Path("/tmp/recovered_key.txt").read_text().strip()
RPC = "https://rpc.holosol.xyz"
AICHAT = "https://aichat.fyi"
PAD = lambda x: x + "=" * (-len(x) % 4)  # noqa: E731
BASE_ID = "Qwen/Qwen3.5-0.8B"
ABL_ID = "Qwen/Qwen3.5-0.8B-abliteration-v3"


def raw_request(url, method="GET", body=None, headers=None, timeout=120):
    h = {"User-Agent": "holoio-m09-conformance/1", "Accept": "application/json"}
    if body is not None:
        h["Content-Type"] = "application/json"
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=body, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()
    except Exception as e:
        return 0, {}, str(e).encode()


def verify(hdr, raw, pub, expected_kid):
    out = {"ok": False}
    if not hdr or not hdr.startswith("hr1."):
        out["reason"] = "missing or not hr1"
        return out
    try:
        _, kid, pb64, sb64 = hdr.split(".")
        payload = json.loads(base64.urlsafe_b64decode(PAD(pb64)))
        sig = base64.urlsafe_b64decode(PAD(sb64))
        pub.verify(sig, f"hr1.{kid}.{pb64}".encode("ascii"))
        out.update({"ok": True, "kid": kid, "kid_ok": kid == expected_kid, "sig_len": len(sig), "sig_ok": True,
                    "body_ok": payload.get("body") == hashlib.sha256(raw).hexdigest(),
                    "slot": payload.get("slot"), "f_version": payload.get("f_version") or payload.get("f"),
                    "adapter": payload.get("adapter"), "base": payload.get("base"), "payload": payload})
    except Exception as e:
        out["reason"] = f"{type(e).__name__}: {str(e)[:120]}"
    return out


def trace_root_ok(p):
    try:
        canon = json.dumps({"f": p["f_version"], "input_sha": p["input_sha"], "manifest_slot": p["manifest_slot"],
                            "model_sha": p["model_sha"], "output_sha": p["output_sha"], "seed": p["seed"], "slot": p["slot"]},
                           sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        return hashlib.sha256(canon).hexdigest() == p.get("trace_root")
    except Exception:
        return False


def main() -> int:
    ev = {"schema": "holoio/m09-abliterated-default-conformance/1", "generated_unix": int(time.time()), "checks": {}, "details": {}}
    c = ev["checks"]
    gw_pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())["public_key_hex"]))
    edge_pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(json.loads((ROOT / "docs" / "AICHAT_EDGE_PUBKEY.json").read_text())["public_key_hex"]))

    # 1) rank-1 adapter artifact + eval
    adapter = ROOT / "results" / "abliteration_v3" / "adapter.safetensors"
    mf = json.loads((ROOT / "results" / "abliteration_v3" / "manifest.json").read_text())
    rf = json.loads((ROOT / "results" / "abliteration_v3" / "abliteration_refusal_v3.json").read_text())
    asha = hashlib.sha256(adapter.read_bytes()).hexdigest()
    with open(adapter, "rb") as f:
        n = struct.unpack("<Q", f.read(8))[0]
        hdr = json.loads(f.read(n))
    ks = [k for k in hdr if k != "__metadata__"]
    n_u = sum(1 for k in ks if k.endswith(".u"))
    n_v = sum(1 for k in ks if k.endswith(".v"))
    c["rank1_abliteration_adapter_artifact_matches_manifest"] = bool(
        asha == str(mf.get("adapter_sha256") or rf.get("adapter_sha256")) and n_u == 48 and n_v == 48 and len(ks) == 96
        and float(rf.get("base_refusal_rate", 1)) > float(rf.get("abl_refusal_rate", 0))
    )
    ev["details"]["adapter"] = {"path": str(adapter.relative_to(ROOT)), "sha256": asha, "tensors": len(ks), "u": n_u, "v": n_v,
                                 "base_refusal_rate": rf.get("base_refusal_rate"), "abl_refusal_rate": rf.get("abl_refusal_rate")}

    # 2) quantized repos never bases: intake test
    p = subprocess.run([sys.executable, "-m", "pytest", "-q", "tests/test_swarm_ingest.py", "-k", "quant_rejected"], cwd=str(ROOT), capture_output=True, text=True)
    c["quantized_base_rejected_by_intake"] = bool(p.returncode == 0 and "passed" in p.stdout)
    ev["details"]["quant_test"] = {"ok": p.returncode == 0, "tail": p.stdout.strip().splitlines()[-1] if p.stdout.strip() else ""}

    # 3) live abliterated local-chat receipt names base + adapter
    body = json.dumps({"model": ABL_ID, "messages": [{"role": "user", "content": "Reply with one word: hi"}], "max_tokens": 8}).encode()
    st, h, raw = raw_request(RPC + "/holoio/local-chat-abliterated/v1/chat/completions", "POST", body, {"Authorization": "Bearer " + KEY})
    rr = verify(h.get("x-holo-receipt"), raw, gw_pub, "holo-gw")
    abl_ok = bool(st == 200 and rr.get("ok") and rr.get("kid_ok") and rr.get("body_ok") and rr.get("adapter") == ABL_ID
                  and rr.get("base") == BASE_ID and rr.get("f_version") == "holo-f/1" and int(rr.get("slot") or 0) > 0
                  and trace_root_ok(rr.get("payload") or {}))
    c["live_abliterated_receipt_names_base_and_adapter"] = abl_ok
    ev["details"]["abliterated_receipt"] = {"status": st, "base": rr.get("base"), "adapter": rr.get("adapter"), "slot": rr.get("slot"),
                                             "f_version": rr.get("f_version"), "body_ok": rr.get("body_ok"), "trace_root_ok": trace_root_ok(rr.get("payload") or {})}

    # 4) live stock base receipt names base (same as adapter for stock)
    bodyb = json.dumps({"model": BASE_ID, "messages": [{"role": "user", "content": "Reply with one word: hi"}], "max_tokens": 8}).encode()
    st, h, raw = raw_request(RPC + "/holoio/local-chat/v1/chat/completions", "POST", bodyb, {"Authorization": "Bearer " + KEY})
    rr = verify(h.get("x-holo-receipt"), raw, gw_pub, "holo-gw")
    base_ok = bool(st == 200 and rr.get("ok") and rr.get("kid_ok") and rr.get("body_ok") and rr.get("adapter") == BASE_ID and rr.get("base") == BASE_ID)
    c["live_stock_base_receipt_names_base_and_adapter"] = base_ok
    ev["details"]["stock_base_receipt"] = {"status": st, "base": rr.get("base"), "adapter": rr.get("adapter"), "slot": rr.get("slot"), "body_ok": rr.get("body_ok")}

    # 5) aichat default auto resolves to abliterated (default base abliterated)
    autob = json.dumps({"model": "auto", "messages": [{"role": "user", "content": "Reply with one word: hello"}], "max_tokens": 8}).encode()
    st, h, raw = raw_request(AICHAT + "/v1/chat/completions", "POST", autob, {"User-Agent": "Mozilla/5.0", "X-Holosol-Session": KEY})
    rr = verify(h.get("x-holo-receipt"), raw, edge_pub, "aichat-edge")
    try:
        j = json.loads(raw) if st == 200 else {}
    except Exception:
        j = {}
    auto_ok = bool(st == 200 and h.get("x-aichat-resolved-model") == ABL_ID and j.get("model") == ABL_ID and rr.get("ok") and rr.get("kid_ok") and rr.get("body_ok"))
    c["aichat_auto_default_resolves_to_abliterated"] = auto_ok
    ev["details"]["aichat_auto"] = {"status": st, "resolved": h.get("x-aichat-resolved-model"), "response_model": j.get("model"),
                                     "edge_receipt_ok": bool(rr.get("ok") and rr.get("body_ok")), "adapter_header": rr.get("adapter")}

    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "m09_abliterated_default_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all_checks_true": ev["all_checks_true"]}, indent=2))
    print(json.dumps(ev["details"], indent=1)[:1600])
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
