#!/usr/bin/env python3
"""HoloIO MCP 2026-07-28 client helper (Streamable HTTP stateless).

Speaks the stateless revision: per-request _meta protocol version and client
capabilities, Streamable HTTP headers (MCP-Protocol-Version, Mcp-Method,
Mcp-Name), MRTR input_required loop (client callbacks fulfill inputRequests and
retry with inputResponses + requestState), and tasks extension polling.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

PROTOCOL_VERSION = "2026-07-28"


class McpError(RuntimeError):
    def __init__(self, status: int, error: dict):
        super().__init__(f"MCP HTTP {status}: {error}")
        self.status = status
        self.error = error


class HoloMcpClient:
    def __init__(self, endpoint: str = "https://rpc.holosol.xyz/holoio/mcp", session: str = "", client_name: str = "holoio-mcp-client", client_version: str = "1.0"):
        self.endpoint = endpoint
        self.session = session
        self.client_info = {"name": client_name, "version": client_version}
        self.capabilities: dict = {}
        self.traceparent: str | None = None
        self._id = 0

    def _next_id(self):
        self._id += 1
        return self._id

    def request(self, method: str, params: dict | None = None, capabilities: dict | None = None, extra_headers: dict | None = None):
        params = dict(params or {})
        meta = {"io.modelcontextprotocol/protocolVersion": PROTOCOL_VERSION,
                "io.modelcontextprotocol/clientInfo": self.client_info,
                "io.modelcontextprotocol/clientCapabilities": self.capabilities if capabilities is None else capabilities}
        if self.traceparent:
            meta["traceparent"] = self.traceparent
        params["_meta"] = meta
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                   "User-Agent": "holoio-mcp-client/1.0", "MCP-Protocol-Version": PROTOCOL_VERSION, "Mcp-Method": method}
        if method in ("tools/call", "prompts/get") and "name" in params:
            headers["Mcp-Name"] = str(params["name"])
        if method == "resources/read" and "uri" in params:
            headers["Mcp-Name"] = str(params["uri"])
        if self.session:
            headers["Authorization"] = "Bearer " + self.session
        if extra_headers:
            headers.update(extra_headers)
        body = json.dumps({"jsonrpc": "2.0", "id": self._next_id(), "method": method, "params": params}).encode()
        req = urllib.request.Request(self.endpoint, data=body, method="POST", headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                raw = r.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                j = json.loads(raw)
            except Exception:
                j = {"code": -32603, "message": raw[:200].decode("utf-8", "replace")}
            raise McpError(e.code, j.get("error") or j) from None

    def discover(self):
        return self.request("server/discover")["result"]

    def list_tools(self):
        return self.request("tools/list")["result"]

    def list_resources(self):
        return self.request("resources/list")["result"]

    def read_resource(self, uri: str):
        return self.request("resources/read", {"uri": uri})["result"]

    def call_tool(self, name: str, arguments: dict | None = None, input_handler=None, task_handler=None):
        """Call a tool; handles MRTR retries via input_handler(inputRequests) and task polling via task_handler(taskId, pollIntervalMs)."""
        params = {"name": name, "arguments": arguments or {}}
        result = self.request("tools/call", params)["result"]
        if result.get("resultType") == "input_required":
            if input_handler is None:
                raise RuntimeError("Server requested input (MRTR) and no input_handler was provided")
            input_responses = input_handler(result.get("inputRequests") or {})
            retry = dict(params)
            retry["inputResponses"] = input_responses
            if "requestState" in result:
                retry["requestState"] = result["requestState"]
            result = self.request("tools/call", retry)["result"]
        if result.get("resultType") == "task":
            task_id = result["taskId"]
            if task_handler is not None:
                return task_handler(task_id, int(result.get("pollIntervalMs") or 250))
            import time
            for _ in range(300):
                t = self.request("tasks/get", {"taskId": task_id})["result"]
                if t.get("status") in ("completed", "failed", "cancelled"):
                    return t
                time.sleep(max(0.05, min(int(t.get("pollIntervalMs") or 250), 2000) / 1000.0))
            raise TimeoutError(f"task {task_id} did not complete")
        return result

    def wait_task(self, task_id: str, timeout: float = 120.0) -> dict:
        import time
        deadline = time.time() + timeout
        while time.time() < deadline:
            t = self.request("tasks/get", {"taskId": task_id})["result"]
            if t.get("status") in ("completed", "failed", "cancelled"):
                return t
            time.sleep(max(0.05, min(int(t.get("pollIntervalMs") or 250), 2000) / 1000.0))
        raise TimeoutError(f"task {task_id} did not complete")
