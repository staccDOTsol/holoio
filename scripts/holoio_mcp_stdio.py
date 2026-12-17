#!/usr/bin/env python3
"""HoloIO MCP 2026-07-28 stdio transport.

Reads newline-delimited JSON-RPC requests on stdin and writes one JSON-RPC
response line per request on stdout using the shared holoio_mcp.McpServer core.
Stateless: every request carries its own _meta protocol version and capabilities.
Set HOLOSOL_SESSION_KEY to a HoloSol prepaid key to enable paid tools.
"""
from __future__ import annotations

import json
import os
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import holoio_mcp  # noqa: E402


def _chat(session, model, messages, max_tokens, extra=None):
    import holoio_openai_adapter as adapter
    return adapter.upstream_chat(session, model, messages, max_tokens, extra)


def main() -> int:
    server = holoio_mcp.McpServer(chat_fn=_chat, default_session=os.environ.get("HOLOSOL_SESSION_KEY", ""))
    session = os.environ.get("HOLOSOL_SESSION_KEY", "")
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception as e:
            print(json.dumps(holoio_mcp.McpServer._error_obj(None, -32700, "Parse error: " + str(e)[:120]), separators=(",", ":")), flush=True)
            continue
        _status, resp = server.handle_message(msg, http_headers=None, session=session, transport="stdio")
        if resp is not None:
            print(json.dumps(resp, separators=(",", ":")), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
