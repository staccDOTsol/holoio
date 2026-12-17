#!/usr/bin/env python3
"""Read-only HTTP probes of the live aichat.fyi surface + openzoo.fun status."""
from __future__ import annotations

import argparse
import hashlib
import json
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

URLS = [
    ("aichat_index", "https://aichat.fyi/", "GET", ""),
    ("aichat_build", "https://aichat.fyi/build", "GET", ""),
    ("aichat_llms", "https://aichat.fyi/llms.txt", "GET", ""),
    ("aichat_pricing", "https://aichat.fyi/pricing", "GET", ""),
    ("aichat_models", "https://aichat.fyi/v1/models", "GET", ""),
    ("aichat_openapi", "https://aichat.fyi/openapi.json", "GET", ""),
    ("aichat_build_run_get", "https://aichat.fyi/api/build/run", "GET",
     "GET probe only; browser client uses POST (charges curve-priced credits), not executed"),
    ("aichat_build_cairn_get", "https://aichat.fyi/api/build/cairn", "GET",
     "GET probe only; browser client uses POST (optional cairn write), not executed"),
    ("openzoo_fun", "https://openzoo.fun/", "GET", "upstream cafe share origin status"),
]


def probe(url: str, method: str, note: str) -> dict:
    req = urllib.request.Request(url, method=method, headers={
        "User-Agent": "holoio-wholestack-rebake/1 (read-only probe)",
        "Accept": "*/*",
    })
    out = {"url": url, "method": method, "note": note}
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = resp.read(2 * 1024 * 1024)
            headers = {k.lower(): v for k, v in resp.headers.items()}
            out.update({
                "status": int(resp.status),
                "content_type": headers.get("content-type"),
                "bytes_read": len(body),
                "sha256": hashlib.sha256(body).hexdigest(),
                "x_holo_receipt_present": "x-holo-receipt" in headers,
                "x_aichat_ui": headers.get("x-aichat-ui"),
                "x_vercel_error": headers.get("x-vercel-error"),
                "error": None,
            })
    except urllib.error.HTTPError as err:
        body = err.read(256 * 1024)
        headers = {k.lower(): v for k, v in err.headers.items()} if err.headers else {}
        out.update({
            "status": int(err.code),
            "content_type": headers.get("content-type"),
            "bytes_read": len(body),
            "sha256": hashlib.sha256(body).hexdigest(),
            "x_holo_receipt_present": "x-holo-receipt" in headers,
            "x_aichat_ui": headers.get("x-aichat-ui"),
            "x_vercel_error": headers.get("x-vercel-error"),
            "body_preview": body[:200].decode("utf-8", "replace"),
            "error": None,
        })
    except Exception as exc:  # network unavailable/offline is recorded, not fatal
        out.update({"status": None, "error": f"{type(exc).__name__}: {exc}"})
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    results = [probe(url, method, note) for _name, url, method, note in URLS]
    payload = {
        "schema": "holoio/wholestack-surface-probe/1",
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "read_only": True,
        "post_calls_made": False,
        "results": results,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    ok = sum(1 for r in results if r.get("status") == 200)
    print(f"probes={len(results)} http200={ok} errors={sum(1 for r in results if r.get('error'))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
