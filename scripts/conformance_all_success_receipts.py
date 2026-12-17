#!/usr/bin/env python3
"""Verify every success response on adapter read-only/utility routes carries a verifiable hr1 Ed25519 receipt."""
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


def raw(method: str, path: str, body=None, headers=None):
    h = {"User-Agent": "holoio-all-receipts-conformance/1", "Accept": "application/json, text/event-stream, application/x-ndjson"}
    if body is not None:
        h["Content-Type"] = "application/json"
    if headers:
        h.update(headers)
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode() if body is not None else None, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=150) as r:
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
    ev = {"schema": "holoio/all-success-receipts-conformance/1", "generated_unix": int(time.time()), "checks": {}, "details": {}}
    c = ev["checks"]
    cases = [
        ("GET", "/health", None, None),
        ("GET", "/api/tags", None, None),
        ("GET", "/v1/files", None, None),
        ("GET", "/v1beta/files", None, None),
        ("GET", "/holoio/mcp/spans", None, None),
        ("GET", "/holoio/mcp/server-card.json", None, None),
        ("GET", "/holoio/.well-known/agent-card.json", None, None),
        ("GET", "/holoio/a2a/agent-card.json", None, None),
        ("POST", "/holoio/acp", {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1, "clientCapabilities": {}, "clientInfo": {"name": "c", "version": "1"}}}, None),
        ("POST", "/holoio/acp", {"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"cwd": "/tmp", "mcpServers": []}}, None),
        ("POST", "/holoio/a2a", {"jsonrpc": "2.0", "id": "r1", "method": "tasks/get", "params": {"id": "task_missing"}}, None),
        ("GET", "/v1/models", None, None),
        ("GET", "/holoio/v1/pricing", None, None),
        ("GET", "/holoio/openapi.json", None, None),
        ("GET", "/holoio/v1/cairns", None, None),
        ("GET", "/holoio/v1/cairns/anchor", None, None),
        ("GET", "/holoio/rtc/health", None, None),
        ("GET", "/cairn/openapi.json", None, None),
        ("GET", "/cairn/projects", None, None),
        ("GET", "/cairn/runs/stats", None, None),
        ("GET", "/cairn/settings", None, None),
        ("GET", "/holoio/v1/bench", None, None),
        ("GET", "/holoio/v1/bench/cycles", None, None),
        ("GET", "/holoio/v1/bench/series", None, None),
        ("GET", "/holoio/v1/bench/cycles/20261217T040000Z", None, None),
    ]
    results = {}
    for i, (m, p, body, hdrs) in enumerate(cases):
        st, h, rawb = raw(m, p, body, hdrs)
        ok = st == 200 and verify(h.get("x-holo-receipt"), rawb)
        key = f"{m} {p} #{i}"
        results[key] = {"status": st, "bytes": len(rawb), "receipt": ok, "adapter": h.get("x-holoio-adapter")}
        c[f"receipt_{m.lower()}_{p.strip('/').replace('/', '_')}_{i}"] = ok
    ev["details"]["routes"] = results
    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "all_success_receipts_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all": ev["all_checks_true"], "passed": sum(1 for v in c.values() if v), "total": len(c)}, indent=2))
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
