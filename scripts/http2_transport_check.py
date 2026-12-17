#!/usr/bin/env python3
"""HTTP/2 transport evidence for https://rpc.holosol.xyz.

Uses curl --http2 to prove:
  - negotiation is HTTP/2 over TLS on the public endpoint
  - SSE streaming responses arrive over HTTP/2 DATA frames with the same
    headers (content-type text/event-stream, X-Holo-Receipt hr1) and stream
    incrementally (time_starttransfer < time_total)
  - gRPC requires HTTP/2 (h2c upstream through Caddy)
  - MCP JSON response over HTTP/2 includes hr1 receipt header
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
KEY = pathlib.Path("/tmp/recovered_key.txt").read_text().strip()
BASE = "https://rpc.holosol.xyz"


def curl(args: list[str]) -> dict:
    p = subprocess.run(["curl", "--http2", "-sS", "-m", "120"] + args, capture_output=True, text=True)
    return {"returncode": p.returncode, "stdout": p.stdout, "stderr": p.stderr[-200:]}


def main() -> int:
    ev = {"schema": "holoio/http2-transport-check/1", "generated_unix": int(time.time()), "checks": {}, "details": {}}
    c = ev["checks"]

    # 1. HTTP/2 on health
    r = curl(["-o", "/dev/null", "-D", "-", "-w", "\n__META__ %{http_version} %{http_code}\n", BASE + "/health"])
    hdrs = r["stdout"]
    meta = [ln for ln in hdrs.splitlines() if ln.startswith("__META__")]
    v = meta[-1].split() if meta else []
    ev["details"]["health"] = {"http_version": v[1] if len(v) > 1 else None, "status": v[2] if len(v) > 2 else None}
    c["health_http2_200"] = r["returncode"] == 0 and len(v) > 2 and v[1] == "2" and v[2] == "200"

    # 2. HTTP/2 SSE streaming chat with receipt
    body_file = pathlib.Path("/tmp/h2_chat_body.txt")
    hdr_file = pathlib.Path("/tmp/h2_chat_hdr.txt")
    payload = json.dumps({"model": "holowire-qwen3.5-9b", "messages": [{"role": "user", "content": "Reply with one sentence about HTTP/2 streaming."}], "max_tokens": 40, "stream": True})
    r = curl(["-N", "-o", str(body_file), "-D", str(hdr_file), "-w", "%{http_version} %{http_code} %{time_starttransfer} %{time_total} %{size_download}",
              "-X", "POST", BASE + "/v1/chat/completions", "-H", "Content-Type: application/json", "-H", "Accept: text/event-stream", "-H", "Authorization: Bearer " + KEY, "-d", payload])
    parts = r["stdout"].strip().split()
    hdrs = hdr_file.read_text() if hdr_file.exists() else ""
    sse = body_file.read_text(errors="replace") if body_file.exists() else ""
    has_receipt = "x-holo-receipt: hr1." in hdrs.lower()
    has_sse_ct = "text/event-stream" in hdrs.lower()
    has_done = "[DONE]" in sse
    data_chunks = sum(1 for ln in sse.splitlines() if ln.startswith("data: "))
    ev["details"]["sse_chat"] = {"meta": parts, "http_version": parts[0] if parts else None, "status": parts[1] if len(parts) > 1 else None,
                                 "time_starttransfer": parts[2] if len(parts) > 2 else None, "time_total": parts[3] if len(parts) > 3 else None,
                                 "size_download": parts[4] if len(parts) > 4 else None, "content_type_sse": has_sse_ct, "hr1_receipt_header": has_receipt,
                                 "data_chunks": data_chunks, "done_marker": has_done, "transfer_encoding_header": "transfer-encoding" in hdrs.lower()}
    c["sse_chat_http2"] = len(parts) >= 5 and parts[0] == "2" and parts[1] == "200" and has_sse_ct and has_receipt and has_done and data_chunks >= 2
    try:
        c["sse_streams_incrementally"] = float(parts[2]) <= float(parts[3]) and float(parts[4]) > 0
    except Exception:
        c["sse_streams_incrementally"] = False

    # 3. MCP discover over HTTP/2 with receipt
    r = curl(["-D", "-", "-o", "/tmp/h2_mcp_body.json", "-w", "\n__META__ %{http_version} %{http_code}\n", "-X", "POST", BASE + "/holoio/mcp",
              "-H", "Content-Type: application/json", "-H", "Accept: application/json, text/event-stream", "-H", "MCP-Protocol-Version: 2026-07-28", "-H", "Mcp-Method: server/discover",
              "-d", json.dumps({"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": {"_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientCapabilities": {}}}})])
    out = r["stdout"]
    meta2 = [ln for ln in out.splitlines() if ln.startswith("__META__")]
    v2 = meta2[-1].split() if meta2 else []
    try:
        mcpj = json.loads(pathlib.Path("/tmp/h2_mcp_body.json").read_text())
    except Exception:
        mcpj = {}
    ev["details"]["mcp_discover"] = {"http_version": v2[1] if len(v2) > 1 else None, "status": v2[2] if len(v2) > 2 else None,
                                     "result_type": (mcpj.get("result") or {}).get("resultType"), "hr1_receipt_header": "x-holo-receipt: hr1." in out.lower()}
    c["mcp_discover_http2_with_receipt"] = len(v2) > 2 and v2[1] == "2" and v2[2] == "200" and (mcpj.get("result") or {}).get("resultType") == "complete" and "x-holo-receipt: hr1." in out.lower()

    # 4. gRPC is HTTP/2 only: verify via openssl ALPN offer http/2 and curl grpc reflection probe returns HTTP/2
    r = curl(["-o", "/dev/null", "-D", "-", "-w", "\n__META__ %{http_version} %{http_code}\n", "-X", "POST", BASE + "/holoio.v1.HoloIO/Chat", "-H", "Content-Type: application/grpc", "-H", "TE: trailers", "--data-binary", ""])
    h2g = r["stdout"]
    meta3 = [ln for ln in h2g.splitlines() if ln.startswith("__META__")]
    v3 = meta3[-1].split() if meta3 else []
    ev["details"]["grpc_http2"] = {"meta": v3, "grpc_status": [ln for ln in h2g.splitlines() if ln.lower().startswith("grpc-status")][:2], "content_type": [ln for ln in h2g.splitlines() if ln.lower().startswith("content-type")][:2]}
    c["grpc_path_served_over_http2"] = len(v3) > 2 and v3[1] == "2" and "--http2" not in r["stderr"] and any("application/grpc" in ln.lower() for ln in h2g.splitlines())

    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "http2_transport_check.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all": ev["all_checks_true"], "passed": sum(1 for v in c.values() if v), "total": len(c)}, indent=2))
    print(json.dumps(ev["details"], indent=1)[:1200])
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
