#!/usr/bin/env python3
"""M22 never-parked lanes monitor conformance: live signed /holoio/v1/lanes/status plus continuous timer samples."""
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
URL = "https://rpc.holosol.xyz/holoio/v1/lanes/status"
PAD = lambda x: x + "=" * (-len(x) % 4)  # noqa: E731


def fetch(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": "holoio-m22-lanes-conformance/1", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()
    except Exception as e:
        return 0, {}, str(e).encode()


def verify(hdr, raw, pub):
    out = {"ok": False}
    if not hdr or not hdr.startswith("hr1."):
        out["reason"] = "missing or not hr1"
        return out
    try:
        _, kid, pb64, sb64 = hdr.split(".")
        payload = json.loads(base64.urlsafe_b64decode(PAD(pb64)))
        sig = base64.urlsafe_b64decode(PAD(sb64))
        pub.verify(sig, f"hr1.{kid}.{pb64}".encode("ascii"))
        out.update({"ok": True, "kid": kid, "sig_len": len(sig), "sig_ok": True,
                    "body_ok": payload.get("body") == hashlib.sha256(raw).hexdigest(),
                    "slot": payload.get("slot"), "f": payload.get("f")})
    except Exception as e:
        out["reason"] = f"{type(e).__name__}: {str(e)[:120]}"
    return out


def main() -> int:
    ev = {"schema": "holoio/m22-lanes-conformance/1", "generated_unix": int(time.time()), "url": URL, "checks": {}, "details": {}}
    c = ev["checks"]
    pub_hex = json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())["public_key_hex"]
    pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(pub_hex))
    st, h, raw = fetch(URL)
    rr = verify(h.get("x-holo-receipt"), raw, pub)
    try:
        j = json.loads(raw) if st == 200 else {}
    except Exception:
        j = {}
    c["lanes_status_http_200_signed_receipt"] = bool(st == 200 and rr.get("ok") and rr.get("body_ok") and rr.get("f") == "holo-f/1" and int(rr.get("slot") or 0) > 0)
    c["schema_available_live_monitor"] = bool(j.get("schema") == "holoio/lanes-status/1" and j.get("available") is True and j.get("monitor_fresh") is True and j.get("monitor_timer_active") is True)
    c["all_lanes_active_now"] = bool(j.get("all_lanes_active") is True and not j.get("inactive_lanes"))
    lanes = j.get("lanes") or {}
    required = ["holo-gw", "holoio-openai-adapter", "holoio-decision", "holoio-local-chat", "holoio-local-chat-abliterated", "holoio-local-ladder", "holowire-registry", "holoio-sign-proxy", "holoio-audio-ws", "holoio-grpc", "holoio-mime", "holoio-onnx", "holoio-webrtc", "holoio-bench-runner", "holoio-lm-eval-runner", "ladder", "local-chat", "local-chat-abliterated", "bench_runners"]
    c["required_lanes_all_present_and_active"] = bool(all(lanes.get(k) is True for k in required) and len(lanes) >= len(required))
    bench = j.get("bench") or {}
    runners = bench.get("runners") or []
    c["both_bench_runners_active_fresh"] = bool(bench.get("status") == "running" and bench.get("all_runners_fresh") and len(runners) >= 2 and {r.get("box") for r in runners} >= {"chi-1", "lt-1"})
    c["zero_paused_samples_so_far"] = bool(j.get("paused_samples_total") == 0 and int(j.get("samples_total") or 0) >= 1)
    c["never_parked_true"] = bool(j.get("never_parked") is True)

    # Wait for at least two timer samples to confirm continuous monitoring keeps sampling.
    first_updated = int(j.get("monitor_updated_unix") or 0)
    samples = int(j.get("samples_total") or 0)
    deadline = time.time() + 50
    while time.time() < deadline and samples < 2:
        time.sleep(4)
        st2, h2, raw2 = fetch(URL)
        try:
            j2 = json.loads(raw2) if st2 == 200 else {}
        except Exception:
            j2 = {}
        samples = int(j2.get("samples_total") or 0)
        if samples >= 2:
            j = j2
            raw = raw2
            h = h2
            rr2 = verify(h2.get("x-holo-receipt"), raw2, pub)
            rr = rr2
            lanes = j.get("lanes") or lanes
    c["continuous_timer_samples_ge_2"] = bool(int(j.get("samples_total") or 0) >= 2 and int(j.get("consecutive_active") or 0) >= 2 and int(j.get("paused_samples_total") or 0) == 0)
    ev["details"] = {
        "receipt": {k: rr.get(k) for k in ("ok", "kid", "sig_len", "body_ok", "slot", "f", "reason")},
        "monitor": {k: j.get(k) for k in ("available", "host", "monitor_updated_unix", "stale_seconds", "monitor_fresh", "monitor_timer_active",
                                           "samples_total", "paused_samples_total", "consecutive_active", "first_sample_unix", "last_sample_unix",
                                           "all_lanes_active", "inactive_lanes", "never_parked")},
        "lanes": lanes,
        "bench": {"cycle_id": bench.get("cycle_id"), "status": bench.get("status"), "suites_done": bench.get("suites_done"),
                  "items_scored": bench.get("items_scored"), "runners": [{"box": r.get("box"), "age_s": r.get("age_s"), "fresh": r.get("fresh")} for r in runners]},
        "samples_observed": int(j.get("samples_total") or 0),
    }
    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "m22_lanes_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all_checks_true": ev["all_checks_true"]}, indent=2))
    print(json.dumps(ev["details"], indent=1)[:1800])
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
