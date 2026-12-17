#!/usr/bin/env python3
"""Produce results/e2e/vulkan_backend_receipt.json from the live AMD Vulkan server.

Runs scripts/vulkan_backend_remote_probe.py on the AMD box over ssh (which
starts a HOLOIO router proxy in front of 127.0.0.1:8080 and probes it with
real HTTP requests), then independently verifies the returned hr1 headers on
mac1 with the main gate's decode_hr1_receipt / verify_hr1_signature helpers.

Honesty:
  * The manifest is a local test manifest for the w7 backend, marked
    canonical=false and NOT anchored on Solana.  The slot number is a live
    finalized slot read from two independent Solana RPC witnesses so the
    manifest slot/f fields are valid and observable, but no on-chain memo pins
    this manifest.
  * The AMD fullstacc venv lacks `cryptography`, so the live proxy signs with
    the stdlib HMAC-SHA256 fallback (`sig_alg: hmac-sha256`).  The Ed25519 path
    is tested locally in tests/test_vulkan_backend.py with a deterministic test
    key (not the pinned holo-gw key).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from holoio.vulkan_backend import (  # noqa: E402
    F_VERSION,
    make_manifest,
    manifest_sha256,
)
from scripts.rebuild_gates import decode_hr1_receipt, verify_hr1_signature  # noqa: E402

PUBLIC_RPCS = [
    "https://solana-rpc.publicnode.com",
    "https://api.mainnet-beta.solana.com",
]


def rpc_get_slot(url):
    body = json.dumps({
        "jsonrpc": "2.0", "id": 1, "method": "getSlot",
        "params": [{"commitment": "finalized"}],
    }).encode()
    req = urllib.request.Request(
        url, data=body,
        headers={"Content-Type": "application/json", "User-Agent": "holoio-w7/1"},
    )
    with urllib.request.urlopen(req, timeout=15) as r:
        d = json.loads(r.read())
    return int(d["result"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--parity", default=os.path.join(ROOT, "results", "e2e", "gguf_parity.json"))
    ap.add_argument("--out", default=os.path.join(ROOT, "results", "e2e", "vulkan_backend_receipt.json"))
    ap.add_argument("--ssh-host", default="amd")
    ap.add_argument("--remote-python", default=r"C:\Users\User\fullstacc-factory\env\Scripts\python.exe")
    ap.add_argument("--remote-dir", default=r"C:\Users\User\holoio")
    ap.add_argument("--llama-url", default="http://127.0.0.1:8080/completion")
    ap.add_argument("--key-seed", default="w7-vulkan-gguf-backend-test-key")
    ap.add_argument("--key-id", default="w7-vulkan")
    args = ap.parse_args()

    # 1. live finalized slot witnesses (only used for manifest slot field validity)
    slots = {}
    for url in PUBLIC_RPCS:
        try:
            slots[url] = rpc_get_slot(url)
        except Exception as exc:  # noqa: BLE001
            slots[url] = f"error: {type(exc).__name__}: {exc}"
    ok_slots = [v for v in slots.values() if isinstance(v, int)]
    slot = min(ok_slots) if ok_slots else 0
    slot_agreement = len(ok_slots) >= 2 and abs(max(ok_slots) - min(ok_slots)) <= 16

    parity = json.load(open(args.parity))
    model_sha = parity["meta"]["checkpoint_sha256"]
    gguf_path = os.path.join(ROOT, "results", "e2e", "holoio-1.gguf")
    gguf_sha = None
    if os.path.exists(gguf_path):
        import hashlib
        h = hashlib.sha256()
        with open(gguf_path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        gguf_sha = h.hexdigest()
    manifest = make_manifest(slot, model_sha, gguf_sha)
    manifest["rule"] = (
        "LOCAL TEST MANIFEST for w7 Vulkan/GGUF backend; NOT anchored on Solana; "
        "canonical=false until f assigns verifiers"
    )
    # use 3 parity cases across tasks
    want_names = ["echo_08", "frame_16", "tracker_01"]
    cases = []
    for c in parity["cases"]:
        if c["name"] in want_names:
            cases.append({
                "name": c["name"],
                "task": c["task_name"],
                "src_hex": c["src_hex"],
                "expected_hex": c["expected_hex"],
                "max_new": c["n_predict"],
            })

    # 2. upload updated module + remote probe
    for local, rel in [
        (os.path.join(ROOT, "holoio", "vulkan_backend.py"), "holoio/vulkan_backend.py"),
        (os.path.join(ROOT, "scripts", "vulkan_backend_remote_probe.py"), "scripts/vulkan_backend_remote_probe.py"),
    ]:
        dest = args.remote_dir.replace("\\", "/").rstrip("/") + "/" + rel
        rc = subprocess.run(["scp", "-q", local, f"{args.ssh_host}:{dest}"], timeout=60)
        if rc.returncode != 0:
            raise SystemExit(f"scp failed for {local}")

    job = {
        "llama_url": args.llama_url,
        "repo": args.remote_dir,
        "manifest": manifest,
        "model_sha": model_sha,
        "gguf_sha256": gguf_sha,
        "key_seed": args.key_seed,
        "key_id": args.key_id,
        "sig_alg": "hmac-sha256",
        "timeout": 60,
        "cases": cases,
    }
    remote_script = args.remote_dir.rstrip("\\/") + r"\scripts\vulkan_backend_remote_probe.py"
    cmd = ["ssh", args.ssh_host, f'{args.remote_python} "{remote_script}"']
    p = subprocess.run(
        cmd, input=json.dumps(job), capture_output=True, text=True, timeout=300
    )
    if p.returncode != 0:
        raise SystemExit(f"remote probe failed rc={p.returncode}: {p.stderr[-800:]}")
    out_stdout = p.stdout.strip()
    i, j = out_stdout.find("{"), out_stdout.rfind("}")
    if i < 0 or j <= i:
        raise SystemExit(f"no JSON from remote probe: {out_stdout[:300]!r}")
    remote = json.loads(out_stdout[i:j + 1])

    # 3. independent mac1 verification of returned hr1 headers with main gate helpers
    hmac_key_hex = args.key_seed.encode("utf-8").hex()
    local_checks = {}
    for c in remote.get("cases", []):
        hdr = c.get("receipt_header") or ""
        obj, err = decode_hr1_receipt(hdr)
        ok_sig, kid, sig_err = verify_hr1_signature(hdr, {args.key_id: hmac_key_hex}, {})
        body_b = None
        if c.get("body_b64"):
            import base64
            body_b = base64.b64decode(c["body_b64"])
        import hashlib
        c["mac1_gate_decode_ok"] = err is None
        c["mac1_gate_decode_error"] = err
        c["mac1_gate_signature_valid"] = bool(ok_sig)
        c["mac1_gate_signature_error"] = sig_err
        c["mac1_gate_body_sha_matches"] = bool(
            obj and body_b is not None and obj["body"] == hashlib.sha256(body_b).hexdigest()
        )
        local_checks[c["name"]] = all(c["checks"].values()) and err is None and ok_sig and c["mac1_gate_body_sha_matches"]

    all_checks = bool(
        remote.get("all_checks_true")
        and all(local_checks.values())
        and len(local_checks) == len(cases)
    )
    out = {
        "schema": "holoio/vulkan_backend_receipt/1",
        "generated_by": "scripts/run_vulkan_receipt_evidence.py",
        "remote_host": args.ssh_host,
        "llama_url": args.llama_url,
        "proxy_url": remote.get("proxy_url"),
        "sig_alg": remote.get("sig_alg"),
        "public_key_hex": remote.get("public_key_hex"),
        "key_id": args.key_id,
        "manifest": manifest,
        "manifest_slot": slot,
        "manifest_sha256": manifest_sha256(manifest),
        "f": F_VERSION,
        "model_sha": model_sha,
        "gguf_sha256": gguf_sha,
        "manifest_honesty": {
            "anchored_on_solana": False,
            "canonical": False,
            "slot_source": "min of two independent finalized getSlot observations; only used so the manifest slot field is a real finalized slot",
            "solana_get_slot_witnesses": slots,
            "solana_slot_agreement_within_16": slot_agreement,
        },
        "signing_honesty": {
            "remote_venv_has_cryptography": False,
            "live_proxy_sig_alg": remote.get("sig_alg"),
            "ed25519_path": "covered by local tests/test_vulkan_backend.py (deterministic w7 test key, not holo-gw pinned key)",
        },
        "health": remote.get("health"),
        "cases": remote.get("cases"),
        "mac1_gate_verification": local_checks,
        "all_checks_true": all_checks,
    }
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w") as f:
        json.dump(out, f, indent=1)
    print(json.dumps({
        "out": args.out,
        "all_checks_true": all_checks,
        "manifest_slot": slot,
        "manifest_sha256": out["manifest_sha256"],
        "sig_alg": out["sig_alg"],
        "cases": {c["name"]: c["checks"] for c in remote.get("cases", [])},
        "mac1_gate_verification": local_checks,
    }, indent=1))
    return 0 if all_checks else 1


if __name__ == "__main__":
    sys.exit(main())
