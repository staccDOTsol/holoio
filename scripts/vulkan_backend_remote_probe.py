"""Run on the AMD box: start the HOLOIO Vulkan router proxy in front of the
already-running llama-server (127.0.0.1:8080) and probe it over HTTP to prove
that every response carries X-Holo-Receipt + manifest slot/f headers.

Reads a JSON job from stdin, prints one JSON document to stdout.

Job schema:
  {
    "llama_url": "http://127.0.0.1:8080/completion",
    "repo": "C:\\Users\\User\\holoio",
    "manifest": {...manifest(S) dict...},
    "model_sha": "...",
    "gguf_sha256": "...",
    "key_seed": "...",
    "key_id": "w7-vulkan",
    "sig_alg": "hmac-sha256",          # remote venv has no cryptography
    "timeout": 60,
    "cases": [{"name": "...", "task": "echo", "src_hex": "...", "expected_hex": "..."}]
  }

Stdlib + numpy (via holoio) only.  Only makes local HTTP requests to
127.0.0.1 llama-server.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import threading
import time
import urllib.request

REPO = os.environ.get("HOLOIO_REPO", r"C:\Users\User\holoio")
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from holoio.vulkan_backend import (  # noqa: E402
    HEADER_NAME,
    MANIFEST_F_HEADER,
    MANIFEST_SHA_HEADER,
    MANIFEST_SLOT_HEADER,
    HoloVulkanBackend,
    ReceiptSigner,
    make_server,
    manifest_sha256,
    verify_receipt,
)


def main():
    job = json.loads(sys.stdin.read())
    repo = job.get("repo") or REPO
    if repo not in sys.path:
        sys.path.insert(0, repo)
    manifest = job["manifest"]
    manifest_sha = manifest_sha256(manifest)
    signer = ReceiptSigner.from_seed(
        job["key_seed"], key_id=job.get("key_id", "w7-vulkan"),
        alg=job.get("sig_alg", "hmac-sha256"),
    )
    backend = HoloVulkanBackend(
        job.get("llama_url", "http://127.0.0.1:8080/completion"),
        manifest=manifest,
        signer=signer,
        model_sha=job.get("model_sha", ""),
        gguf_sha256=job.get("gguf_sha256"),
        timeout=float(job.get("timeout", 60)),
    )
    srv = make_server(backend, "127.0.0.1", 0)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    out = {
        "backend": "amd_vulkan_llama_cpp",
        "proxy_url": base,
        "llama_url": backend.llama_url,
        "sig_alg": signer.alg,
        "public_key_hex": signer.public_key_hex,
        "manifest_slot": manifest["slot"],
        "manifest_f": manifest["f"],
        "manifest_sha256": manifest_sha,
        "model_sha": backend.model_sha,
        "gguf_sha256": backend.gguf_sha256,
        "health": None,
        "cases": [],
    }

    # health endpoint also emits receipt + manifest headers
    try:
        with urllib.request.urlopen(base + "/health", timeout=10) as r:
            h_body = r.read()
            h_hdrs = {k.lower(): v for k, v in r.headers.items()}
        rec, err = verify_receipt(
            h_hdrs.get("x-holo-receipt", ""), hmac_key=job["key_seed"].encode()
        )
        out["health"] = {
            "status": 200,
            "headers": {k: v for k, v in h_hdrs.items() if k.startswith("x-holo")},
            "body_sha256": hashlib.sha256(h_body).hexdigest(),
            "receipt": rec,
            "signature_valid": err is None,
            "body_sha_matches": bool(rec and rec["body"] == hashlib.sha256(h_body).hexdigest()),
        }
    except Exception as exc:  # noqa: BLE001
        out["health"] = {"error": f"{type(exc).__name__}: {exc}"}

    for case in job.get("cases", []):
        rec_out = {
            "name": case["name"],
            "task": case.get("task"),
            "status": None,
            "error": None,
            "elapsed_s": None,
            "headers": None,
            "receipt_header": None,
            "receipt": None,
            "body_sha256": None,
            "body_b64": None,
            "payload": None,
            "checks": {},
        }
        try:
            req_body = {
                "task": case["task"],
                "src_hex": case["src_hex"],
                "max_new": case.get("max_new"),
            }
            req = urllib.request.Request(
                base + "/run",
                data=json.dumps(req_body).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            t0 = time.perf_counter()
            with urllib.request.urlopen(req, timeout=float(job.get("timeout", 60))) as r:
                status = r.status
                hdrs = {k.lower(): v for k, v in r.headers.items()}
                body = r.read()
            elapsed = time.perf_counter() - t0
            payload = json.loads(body)
            header = hdrs.get("x-holo-receipt", "")
            rec, err = verify_receipt(header, hmac_key=job["key_seed"].encode())
            checks = {
                "status_200": status == 200,
                "receipt_header_present": bool(header),
                "manifest_headers_match": (
                    hdrs.get(MANIFEST_SLOT_HEADER.lower()) == str(manifest["slot"])
                    and hdrs.get(MANIFEST_SHA_HEADER.lower()) == manifest_sha
                    and hdrs.get(MANIFEST_F_HEADER.lower()) == manifest["f"]
                ),
                "signature_valid": err is None,
                "body_sha_matches": bool(rec and rec["body"] == hashlib.sha256(body).hexdigest()),
                "output_sha_matches": bool(rec and rec["output_sha"] == payload["output_sha"]),
                "output_exact_expected": payload["output_hex"] == case["expected_hex"],
                "slot_f_match": bool(
                    rec and rec["slot"] == manifest["slot"] and rec["f"] == manifest["f"]
                ),
                "manifest_in_receipt": bool(
                    rec
                    and rec["manifest"]["slot"] == manifest["slot"]
                    and rec["manifest"]["sha256"] == manifest_sha
                    and rec["manifest"]["f"] == manifest["f"]
                ),
                "payment_null_and_unverified": bool(
                    rec
                    and rec["payment"] is None
                    and rec["verification"] == {"status": "unverified", "ref": None}
                    and payload["verification"] == {"status": "unverified", "ref": None}
                ),
                "manifest_slot_header_matches_receipt": bool(
                    rec and str(rec["slot"]) == hdrs.get(MANIFEST_SLOT_HEADER.lower())
                ),
            }
            rec_out.update({
                "status": status,
                "elapsed_s": round(elapsed, 6),
                "headers": {k: v for k, v in hdrs.items() if k.startswith("x-holo")},
                "receipt_header": header,
                "receipt": rec,
                "body_sha256": hashlib.sha256(body).hexdigest(),
                "body_b64": base64.b64encode(body).decode("ascii"),
                "payload": payload,
                "checks": checks,
                "error_detail": err,
            })
        except Exception as exc:  # noqa: BLE001
            rec_out["error"] = f"{type(exc).__name__}: {exc}"
        out["cases"].append(rec_out)

    out["all_checks_true"] = bool(
        out.get("health")
        and out["health"].get("signature_valid")
        and out["health"].get("body_sha_matches")
        and out["cases"]
        and all(all(c.get("checks", {}).values()) for c in out["cases"])
    )
    srv.shutdown()
    srv.server_close()
    sys.stdout.write(json.dumps(out))


if __name__ == "__main__":
    main()
