#!/usr/bin/env python3
"""HoloIO MCP 2026-07-28 stateless server core.

Implements the 2026-07-28 Model Context Protocol revision over Streamable HTTP
and stdio:
  - stateless per-request _meta (no initialize, no Mcp-Session-Id)
  - server/discover with supportedVersions, capabilities and cache TTL
  - tools/list (deterministic, ttlMs + cacheScope), tools/call
  - resources/list, resources/templates/list, resources/read (error -32602)
  - prompts/list, prompts/get
  - MRTR input_required with HMAC-signed requestState and inputResponses retry
  - tasks extension (io.modelcontextprotocol/tasks): CreateTaskResult resultType
    "task", tasks/get polling, tasks/update, tasks/cancel, SQLite durable store
  - MCP Apps extension (io.modelcontextprotocol/ui): ui:// resource + tool
    _meta.ui.resourceUri
  - OpenTelemetry trace context propagation (traceparent/tracestate/baggage in
    _meta) and GenAI-convention span records
  - Streamable HTTP header validation (MCP-Protocol-Version, Mcp-Method,
    Mcp-Name) with -32020 HeaderMismatch, -32021 MissingRequiredClientCapability,
    -32022 UnsupportedProtocolVersion, 404 + -32601 unknown method.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import pathlib
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone

PROTOCOL_VERSION = "2026-07-28"
SUPPORTED_VERSIONS = [PROTOCOL_VERSION]
SERVER_INFO = {"name": "holoio", "title": "HoloIO Gateway", "version": "0.50.0"}
PUBLIC_BASE = os.environ.get("HOLOIO_MCP_PUBLIC_BASE", "https://rpc.holosol.xyz")
ROOT = pathlib.Path(__file__).resolve().parents[1]
TRACEPARENT_RE = re.compile(r"^([0-9a-f]{2})-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})$")
SESSION_RE = re.compile(r"^hs_[A-Za-z0-9_-]{8,80}$")
DEFAULT_MODEL = os.environ.get("HOLOIO_MCP_DEFAULT_MODEL", "holowire-qwen3.5-9b")

TOOLS = [
    {
        "name": "holoio_bench",
        "title": "HoloIO live bench snapshot",
        "description": "Fetch the live HoloIO bench cycle digest: cycle id, model, counts, items scored, and suite row names.",
        "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 8, "description": "Max row names to include"}}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "holoio_chat",
        "title": "HoloIO routed chat completion",
        "description": "Run a paid chat completion through the HoloIO routed model swarm. Requires a HoloSol prepaid key on the request (Authorization: Bearer hs_...) or HOLOSOL_SESSION_KEY on stdio.",
        "inputSchema": {"type": "object", "properties": {
            "prompt": {"type": "string", "description": "User prompt"},
            "model": {"type": "string", "default": DEFAULT_MODEL, "description": "Routed graph model id"},
            "system": {"type": "string", "description": "Optional system instruction"},
            "max_tokens": {"type": "integer", "minimum": 1, "maximum": 2048, "default": 128},
        }, "required": ["prompt"], "additionalProperties": False},
        "outputSchema": {"type": "object", "properties": {
            "reply": {"type": "string"}, "model": {"type": "string"}, "resolved_model": {"type": "string"},
            "credits_charged": {"type": "integer"}, "quote_micro_usd": {"type": "integer"}, "receipt_sha256": {"type": "string"},
        }, "required": ["reply", "model"]},
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False},
    },
    {
        "name": "holoio_confirm",
        "title": "MRTR confirmation demo",
        "description": "Demonstrates Multi Round-Trip Requests: returns resultType input_required with an elicitation/create input request and signed requestState; retry with inputResponses to complete.",
        "inputSchema": {"type": "object", "properties": {"action": {"type": "string", "description": "Action text to confirm"}}, "required": ["action"], "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "holoio_draft",
        "title": "MRTR sampling demo",
        "description": "Demonstrates MRTR sampling: returns resultType input_required with a sampling/createMessage input request when the client declares sampling capability; retry with inputResponses to complete.",
        "inputSchema": {"type": "object", "properties": {"topic": {"type": "string", "description": "Topic to draft one sentence about"}}, "required": ["topic"], "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "holoio_long_job",
        "title": "MCP tasks long job",
        "description": "Run a paid HoloIO chat call. Clients advertising the io.modelcontextprotocol/tasks extension get a CreateTaskResult (resultType task) and poll tasks/get; other clients get the synchronous result.",
        "inputSchema": {"type": "object", "properties": {
            "prompt": {"type": "string"}, "model": {"type": "string", "default": DEFAULT_MODEL},
            "max_tokens": {"type": "integer", "minimum": 1, "maximum": 2048, "default": 128},
        }, "required": ["prompt"], "additionalProperties": False},
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False},
    },
    {
        "name": "holoio_models",
        "title": "HoloIO live model registry",
        "description": "List live graph-discovered models from the HoloIO registry.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "holoio_openapi_call",
        "title": "OpenAPI 3 operation tool",
        "description": "Load an OpenAPI 3 service document by public URL and invoke one operation by operationId or 'METHOD /path'. Path params are substituted; remaining params become query string for GET/DELETE or JSON body for POST/PUT/PATCH.",
        "inputSchema": {"type": "object", "properties": {
            "url": {"type": "string", "description": "OpenAPI 3 document URL"},
            "operation": {"type": "string", "description": "operationId or 'METHOD /path'"},
            "params": {"type": "object", "description": "Path/query/body parameters"},
            "body": {"description": "Optional explicit JSON body"},
        }, "required": ["url", "operation"], "additionalProperties": False},
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "holoio_pricing",
        "title": "HoloIO live pricing",
        "description": "Fetch the live scope-based micro-USD pricing quote summary.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "holoio_ui_bench",
        "title": "HoloIO bench MCP App",
        "description": "Returns live bench numbers and a UI resource link (ui://holoio/bench.html) for MCP Apps hosts.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "_meta": {"ui": {"resourceUri": "ui://holoio/bench.html"}},
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
    },
]

BENCH_APP_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"/><meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>HoloIO bench app</title>
<style>
body{margin:0;font:14px/1.4 -apple-system,BlinkMacSystemFont,Segoe UI,sans-serif;background:#0b1020;color:#e8eefc}
main{max-width:760px;margin:0 auto;padding:18px}
h1{font-size:18px;margin:0 0 4px}
.sub{color:#94a3c0;font-size:12px;margin-bottom:14px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px;margin-bottom:14px}
.kpi{background:#151d35;border:1px solid #253154;border-radius:10px;padding:10px 12px}
.kpi b{display:block;font-size:22px;color:#7ef0c0}
.kpi span{font-size:11px;color:#94a3c0;text-transform:uppercase;letter-spacing:.04em}
.bar{display:flex;gap:8px;align-items:center;margin-bottom:12px}
button{background:#5b6cff;color:#fff;border:0;border-radius:8px;padding:8px 14px;font-weight:600;cursor:pointer}
button.ghost{background:#1d2744;color:#c9d4ee}
.pill{font-size:11px;padding:3px 8px;border-radius:999px;background:#1d2744;color:#c9d4ee}
.rows{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:8px}
.row{background:#121a30;border:1px solid #233054;border-radius:8px;padding:8px 10px;font-size:12px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.err{color:#ff9b9b;font-size:12px}
</style></head>
<body><main>
<h1>HoloIO live bench</h1>
<div class="sub">MCP App resource ui://holoio/bench.html - live numbers from rpc.holosol.xyz (first-party, canonical false)</div>
<div class="bar"><button id="refresh">Refresh live</button><span class="pill" id="status">loading</span><span class="pill" id="cycle">cycle -</span></div>
<div class="grid" id="kpis"></div>
<div class="rows" id="rows"></div>
<div class="err" id="err"></div>
</main>
<script>
const BASE="https://rpc.holosol.xyz";
async function load(){
  const st=document.getElementById("status");st.textContent="fetching";
  document.getElementById("err").textContent="";
  try{
    const [b,p]=await Promise.all([fetch(BASE+"/holoio/v1/bench",{cache:"no-store"}).then(r=>r.json()),fetch(BASE+"/holoio/v1/pricing",{cache:"no-store"}).then(r=>r.json())]);
    const c=b.counts||{};
    document.getElementById("cycle").textContent="cycle "+(b.cycle_id||"-");
    const kp=[["items scored",b.items_scored],["suites",Object.keys(b.rows||{}).length],["outside",c.outside],["holoio only",c.holoio_only],["harness pending",c.harness_pending],["base micro-USD",p.base_micro_usd]];
    document.getElementById("kpis").innerHTML=kp.map(([k,v])=>`<div class="kpi"><b>${v??"-"}</b><span>${k}</span></div>`).join("");
    const keys=Object.keys(b.rows||{}).slice(0,12);
    document.getElementById("rows").innerHTML=keys.map(k=>`<div class="row"><b>${k}</b> - ${(b.rows[k].category||"row")}</div>`).join("");
    st.textContent="live";
  }catch(e){document.getElementById("err").textContent="fetch failed: "+e;st.textContent="error";}
}
document.getElementById("refresh").addEventListener("click",load);
load();
</script></body></html>"""


def iso_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def ub64u(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def canon(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha256_hex(data) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def http_json(url: str, timeout: int = 12):
    req = urllib.request.Request(url, headers={"User-Agent": "HoloIO-MCP/0.50", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, json.loads(r.read())


def verify_public_url(url: str):
    import ipaddress
    import socket
    from urllib.parse import urlparse
    u = urlparse(url)
    if u.scheme not in ("http", "https"):
        raise ValueError("only http and https URLs are allowed")
    host = u.hostname
    if not host:
        raise ValueError("URL host is required")
    for _fam, _t, _p, _c, sa in socket.getaddrinfo(host, u.port or (443 if u.scheme == "https" else 80), proto=socket.IPPROTO_TCP):
        ip = ipaddress.ip_address(sa[0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            raise ValueError("blocked private or local address: " + str(ip))
    return u


class McpServer:
    def __init__(self, chat_fn=None, default_session: str = "", base_url: str = PUBLIC_BASE, data_dir: str | None = None):
        self.chat_fn = chat_fn
        self.default_session = default_session
        self.base_url = base_url.rstrip("/")
        self.data_dir = pathlib.Path(data_dir or os.environ.get("HOLOIO_MCP_DATA_DIR") or self._default_data_dir())
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.state_key = self._load_state_key()
        self.db_path = self.data_dir / "tasks.db"
        self._init_db()
        self._spans_mem: list[dict] = []
        self._openapi_cache: dict[str, dict] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _default_data_dir() -> str:
        if os.access("/var/lib", os.W_OK) or os.path.isdir("/var/lib/holoio-mcp"):
            try:
                pathlib.Path("/var/lib/holoio-mcp").mkdir(parents=True, exist_ok=True)
                if os.access("/var/lib/holoio-mcp", os.W_OK):
                    return "/var/lib/holoio-mcp"
            except Exception:
                pass
        return str(ROOT / "results" / "holoio_mcp")

    def _load_state_key(self) -> bytes:
        kf = self.data_dir / "state.key"
        if kf.exists():
            return bytes.fromhex(kf.read_text().strip())
        key = os.urandom(32)
        kf.write_text(key.hex())
        try:
            os.chmod(kf, 0o600)
        except Exception:
            pass
        return key

    def _conn(self):
        c = sqlite3.connect(self.db_path, timeout=10)
        c.row_factory = sqlite3.Row
        return c

    def _init_db(self):
        with self._conn() as c:
            c.execute("CREATE TABLE IF NOT EXISTS tasks (task_id TEXT PRIMARY KEY, status TEXT, status_message TEXT, created_at TEXT, last_updated_at TEXT, ttl_ms INTEGER, poll_interval_ms INTEGER, result_json TEXT, error_json TEXT, input_requests_json TEXT)")
            c.execute("UPDATE tasks SET status='failed', error_json=?, last_updated_at=? WHERE status IN ('working','input_required')",
                      (json.dumps({"code": -32603, "message": "Server restarted before task finished"}), iso_now()))

    # ---------------- JSON-RPC helpers ----------------
    @staticmethod
    def _error_obj(msg_id, code: int, message: str, data=None) -> dict:
        err = {"code": int(code), "message": message}
        if data is not None:
            err["data"] = data
        return {"jsonrpc": "2.0", "id": msg_id, "error": err}

    def _result(self, msg_id, result: dict, trace_ctx: dict | None = None) -> dict:
        result = dict(result)
        result.setdefault("resultType", "complete")
        meta = dict(result.get("_meta") or {})
        meta["io.modelcontextprotocol/serverInfo"] = SERVER_INFO
        if trace_ctx:
            if trace_ctx.get("traceparent"):
                meta["traceparent"] = trace_ctx["traceparent"]
            if trace_ctx.get("tracestate"):
                meta["tracestate"] = trace_ctx["tracestate"]
            if trace_ctx.get("baggage"):
                meta["baggage"] = trace_ctx["baggage"]
        result["_meta"] = meta
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    @staticmethod
    def _parse_traceparent(tp: str | None, meta: dict) -> tuple[dict, str | None]:
        """Validate W3C traceparent and build the child context echoed in results."""
        if not tp:
            return {"trace_id": uuid.uuid4().hex, "span_id": uuid.uuid4().hex[:16], "parent_span_id": None, "traceparent": None, "sampled": True}, None
        m = TRACEPARENT_RE.match(tp)
        if not m:
            return {}, "Invalid traceparent format in _meta"
        ver, trace_id, parent_span, flags = m.groups()
        if ver != "00" or trace_id == "0" * 32 or parent_span == "0" * 16:
            return {}, "Invalid traceparent values in _meta"
        span_id = uuid.uuid4().hex[:16]
        child = f"00-{trace_id}-{span_id}-{flags}"
        ctx = {"trace_id": trace_id, "span_id": span_id, "parent_span_id": parent_span, "traceparent": child, "sampled": flags != "00",
               "tracestate": meta.get("tracestate"), "baggage": meta.get("baggage")}
        return ctx, None

    def _record_span(self, name: str, trace_ctx: dict, start_ns: int, attributes: dict, status: str = "OK"):
        end_ns = time.time_ns()
        span = {
            "trace_id": trace_ctx.get("trace_id"), "span_id": trace_ctx.get("span_id"), "parent_span_id": trace_ctx.get("parent_span_id"),
            "name": name, "kind": "SERVER", "start_time_unix_nano": start_ns, "end_time_unix_nano": end_ns,
            "duration_ms": round((end_ns - start_ns) / 1e6, 3), "status": {"code": status},
            "attributes": {k: v for k, v in attributes.items() if v is not None},
            "resource": {"service.name": "holoio-mcp", "mcp.protocol.version": PROTOCOL_VERSION},
        }
        with self._lock:
            self._spans_mem.append(span)
            self._spans_mem = self._spans_mem[-100:]
            try:
                with (self.data_dir / "otel_spans.jsonl").open("a") as f:
                    f.write(json.dumps(span, separators=(",", ":")) + "\n")
            except Exception:
                pass
        return span

    def recent_spans(self, limit: int = 50) -> list[dict]:
        with self._lock:
            return self._spans_mem[-limit:]

    # ---------------- requestState HMAC ----------------
    def _sign_state(self, payload: dict) -> str:
        body = b64u(canon(payload))
        sig = b64u(hmac.new(self.state_key, body.encode("ascii"), hashlib.sha256).digest())
        return body + "." + sig

    def _verify_state(self, token: str) -> dict | None:
        try:
            body, sig = token.split(".", 1)
            expect = b64u(hmac.new(self.state_key, body.encode("ascii"), hashlib.sha256).digest())
            if not hmac.compare_digest(sig, expect):
                return None
            payload = json.loads(ub64u(body))
        except Exception:
            return None
        return payload if isinstance(payload, dict) else None

    # ---------------- tool implementations ----------------
    def _remote_summary(self, kind: str) -> dict:
        if kind == "models":
            _, j = http_json(self.base_url + "/v1/models")
            ids = [m.get("id") for m in (j.get("data") or []) if isinstance(m, dict) and m.get("id")]
            return {"count": len(ids), "models": ids}
        if kind == "pricing":
            _, j = http_json(self.base_url + "/holoio/v1/pricing")
            return {"model_count": len(j.get("models") or {}), "base_micro_usd": j.get("base_micro_usd"), "floor_micro_usd": j.get("floor_micro_usd"),
                    "ceiling_micro_usd": j.get("ceiling_micro_usd"), "deterministic": j.get("deterministic"), "live_billing": j.get("live_billing")}
        _, j = http_json(self.base_url + "/holoio/v1/bench")
        rows = j.get("rows") if isinstance(j.get("rows"), dict) else {}
        return {"cycle_id": j.get("cycle_id"), "model": j.get("model"), "counts": j.get("counts"), "items_scored": j.get("items_scored"),
                "canonical": j.get("canonical", False), "row_count": len(rows), "row_names": sorted(rows.keys())}

    def _call_chat(self, session: str, model: str, prompt: str, system: str | None, max_tokens: int, trace_ctx: dict, tool_name: str, start_ns: int) -> tuple[dict, dict]:
        """Returns (call_tool_result, genai_attrs)."""
        if not self.chat_fn:
            return {"resultType": "complete", "content": [{"type": "text", "text": "MCP server has no chat backend configured"}], "isError": True}, {}
        if not session:
            return {"resultType": "complete", "content": [{"type": "text", "text": "Missing HoloSol prepaid key: send Authorization: Bearer hs_... (or set HOLOSOL_SESSION_KEY for stdio)"}], "isError": True}, {}
        msgs = []
        if system:
            msgs.append({"role": "system", "content": system})
        msgs.append({"role": "user", "content": prompt})
        try:
            up = self.chat_fn(session, model, msgs, max_tokens, None)
        except Exception as e:
            return {"resultType": "complete", "content": [{"type": "text", "text": "chat backend error: " + str(e)[:300]}], "isError": True}, {}
        if up.get("status") != 200:
            msg = str((up.get("json") or {}).get("error") or up.get("json"))[:400]
            return {"resultType": "complete", "content": [{"type": "text", "text": f"upstream HTTP {up.get('status')}: {msg}"}], "isError": True}, {}
        uj = up.get("json") or {}
        hdrs = up.get("headers") or {}
        content = ((uj.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        resolved = hdrs.get("x-aichat-resolved-model") or uj.get("model") or model
        usage = uj.get("usage") or {}
        rec_hdr = hdrs.get("x-holo-receipt") or ""
        try:
            credits = int(hdrs.get("x-holosol-credits-charged") or 0)
        except Exception:
            credits = 0
        try:
            quote = int(hdrs.get("x-holoio-price-micro-usd") or 0)
        except Exception:
            quote = 0
        structured = {"reply": content, "model": model, "resolved_model": resolved, "credits_charged": credits, "quote_micro_usd": quote,
                      "receipt_present": bool(rec_hdr), "receipt_sha256": sha256_hex(rec_hdr) if rec_hdr else ""}
        attrs = {"gen_ai.system": "holoio", "gen_ai.operation.name": "chat", "gen_ai.request.model": model, "gen_ai.response.model": resolved,
                 "gen_ai.usage.input_tokens": int(usage.get("prompt_tokens") or 0), "gen_ai.usage.output_tokens": int(usage.get("completion_tokens") or 0),
                 "gen_ai.response.finish_reasons": ["stop"], "holoio.credits_charged": credits, "holoio.quote_micro_usd": quote,
                 "mcp.method.name": "tools/call", "mcp.tool.name": tool_name}
        return {"resultType": "complete", "content": [{"type": "text", "text": content}], "structuredContent": structured, "isError": False}, attrs

    def _tool_holoio_confirm(self, params: dict, session: str, caps: dict, trace_ctx: dict, start_ns: int):
        args = params.get("arguments") or {}
        action = str(args.get("action") or "").strip()
        if not action:
            return 400, self._error_obj(None, -32602, "Invalid params: action is required"), None
        principal = sha256_hex(session or "anonymous")[:16]
        args_digest = sha256_hex(canon(args))[:32]
        if "inputResponses" not in params:
            if "elicitation" not in caps:
                return 400, self._error_obj(None, -32021, "Missing required client capability: elicitation", {"requiredCapabilities": ["elicitation"]}), None
            state = self._sign_state({"sub": principal, "exp": int(time.time()) + 300, "tool": "holoio_confirm", "args_digest": args_digest, "nonce": uuid.uuid4().hex[:12]})
            result = {
                "resultType": "input_required",
                "inputRequests": {"confirm_action": {"method": "elicitation/create", "params": {
                    "mode": "form", "message": f"Confirm action: {action}",
                    "requestedSchema": {"type": "object", "properties": {"confirm": {"type": "boolean", "title": "Confirm"}}, "required": ["confirm"]},
                }}},
                "requestState": state,
            }
            self._record_span("tools/call", trace_ctx, start_ns, {"gen_ai.operation.name": "execute_tool", "mcp.tool.name": "holoio_confirm", "mcp.method.name": "tools/call", "mcp.protocol.version": PROTOCOL_VERSION, "mcp.result_type": "input_required"})
            return 200, None, result
        state = self._verify_state(str(params.get("requestState") or ""))
        if not state or state.get("sub") != principal or state.get("tool") != "holoio_confirm" or state.get("args_digest") != args_digest or int(state.get("exp") or 0) < int(time.time()):
            return 400, self._error_obj(None, -32602, "Invalid or expired requestState"), None
        responses = params.get("inputResponses")
        if not isinstance(responses, dict):
            return 400, self._error_obj(None, -32602, "Invalid params: inputResponses must be an object"), None
        r = responses.get("confirm_action") or {}
        ok = isinstance(r, dict) and r.get("action") == "accept" and bool((r.get("content") or {}).get("confirm"))
        result = {
            "resultType": "complete",
            "content": [{"type": "text", "text": ("Confirmed: " if ok else "Declined: ") + action}],
            "structuredContent": {"confirmed": bool(ok), "action": action},
            "isError": False,
        }
        self._record_span("tools/call", trace_ctx, start_ns, {"gen_ai.operation.name": "execute_tool", "mcp.tool.name": "holoio_confirm", "mcp.method.name": "tools/call", "mcp.protocol.version": PROTOCOL_VERSION, "mcp.result_type": "complete"})
        return 200, None, result

    def _tool_holoio_draft(self, params: dict, session: str, caps: dict, trace_ctx: dict, start_ns: int):
        args = params.get("arguments") or {}
        topic = str(args.get("topic") or "").strip()
        if not topic:
            return 400, self._error_obj(None, -32602, "Invalid params: topic is required"), None
        principal = sha256_hex(session or "anonymous")[:16]
        args_digest = sha256_hex(canon(args))[:32]
        if "inputResponses" not in params:
            if "sampling" not in caps:
                return 400, self._error_obj(None, -32021, "Missing required client capability: sampling", {"requiredCapabilities": ["sampling"]}), None
            state = self._sign_state({"sub": principal, "exp": int(time.time()) + 300, "tool": "holoio_draft", "args_digest": args_digest, "nonce": uuid.uuid4().hex[:12]})
            result = {
                "resultType": "input_required",
                "inputRequests": {"draft": {"method": "sampling/createMessage", "params": {
                    "messages": [{"role": "user", "content": {"type": "text", "text": f"Draft one sentence about {topic}."}}],
                    "systemPrompt": "You are a concise writer. Reply with one sentence.",
                    "maxTokens": 60,
                    "modelPreferences": {"hints": [{"name": "holowire-qwen3.5-9b"}], "speedPriority": 0.8},
                }}},
                "requestState": state,
            }
            self._record_span("tools/call", trace_ctx, start_ns, {"gen_ai.operation.name": "execute_tool", "mcp.tool.name": "holoio_draft", "mcp.method.name": "tools/call", "mcp.protocol.version": PROTOCOL_VERSION, "mcp.result_type": "input_required"})
            return 200, None, result
        state = self._verify_state(str(params.get("requestState") or ""))
        if not state or state.get("sub") != principal or state.get("tool") != "holoio_draft" or state.get("args_digest") != args_digest or int(state.get("exp") or 0) < int(time.time()):
            return 400, self._error_obj(None, -32602, "Invalid or expired requestState"), None
        responses = params.get("inputResponses")
        if not isinstance(responses, dict) or not isinstance(responses.get("draft"), dict):
            return 400, self._error_obj(None, -32602, "Invalid params: inputResponses.draft is required"), None
        r = responses["draft"]
        content = r.get("content")
        if isinstance(content, dict):
            text = str(content.get("text") or "")
        elif isinstance(content, list):
            text = " ".join(str(x.get("text") or "") for x in content if isinstance(x, dict)).strip()
        else:
            text = str(content or "")
        result = {"resultType": "complete", "content": [{"type": "text", "text": text}], "structuredContent": {"draft": text, "method": "sampling/createMessage", "model": str(r.get("model") or "")}, "isError": False}
        self._record_span("tools/call", trace_ctx, start_ns, {"gen_ai.operation.name": "execute_tool", "mcp.tool.name": "holoio_draft", "mcp.method.name": "tools/call", "mcp.protocol.version": PROTOCOL_VERSION, "mcp.result_type": "complete"})
        return 200, None, result

    def _task_row(self, task_id: str):
        with self._conn() as c:
            return c.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()

    def _task_update(self, task_id: str, **fields):
        if not fields:
            return
        fields["last_updated_at"] = iso_now()
        cols = ", ".join(f"{k}=?" for k in fields)
        with self._conn() as c:
            c.execute(f"UPDATE tasks SET {cols} WHERE task_id=?", [*fields.values(), task_id])

    def _run_job(self, task_id: str, session: str, prompt: str, model: str, max_tokens: int, trace_ctx: dict):
        row = self._task_row(task_id)
        if not row or row["status"] != "working":
            return
        tool_name = "holoio_long_job"
        start_ns = time.time_ns()
        res, attrs = self._call_chat(session, model, prompt, None, max_tokens, trace_ctx, tool_name, start_ns)
        self._record_span("tools/call", trace_ctx, start_ns, {**attrs, "mcp.tool.name": tool_name, "mcp.method.name": "tools/call", "mcp.task.id": task_id, "mcp.protocol.version": PROTOCOL_VERSION})
        with self._conn() as c:
            if res.get("isError"):
                c.execute("UPDATE tasks SET status='failed', error_json=?, last_updated_at=? WHERE task_id=? AND status='working'",
                          (json.dumps({"code": -32603, "message": str((res.get("content") or [{}])[0].get("text") or "task failed")}), iso_now(), task_id))
            else:
                c.execute("UPDATE tasks SET status='completed', result_json=?, last_updated_at=? WHERE task_id=? AND status='working'",
                          (json.dumps(res), iso_now(), task_id))

    def _tool_holoio_long_job(self, params: dict, session: str, caps: dict, trace_ctx: dict, start_ns: int):
        args = params.get("arguments") or {}
        prompt = str(args.get("prompt") or "").strip()
        model = str(args.get("model") or DEFAULT_MODEL)
        max_tokens = int(args.get("max_tokens") or 128)
        if not prompt:
            return 400, self._error_obj(None, -32602, "Invalid params: prompt is required"), None
        exts = (caps.get("extensions") or {}) if isinstance(caps, dict) else {}
        if "io.modelcontextprotocol/tasks" not in exts:
            res, attrs = self._call_chat(session, model, prompt, None, max_tokens, trace_ctx, "holoio_long_job", start_ns)
            self._record_span("tools/call", trace_ctx, start_ns, {**attrs, "mcp.tool.name": "holoio_long_job", "mcp.method.name": "tools/call", "mcp.protocol.version": PROTOCOL_VERSION})
            return 200, None, res
        task_id = "task_" + uuid.uuid4().hex
        now = iso_now()
        with self._conn() as c:
            c.execute("INSERT INTO tasks (task_id, status, status_message, created_at, last_updated_at, ttl_ms, poll_interval_ms, result_json, error_json, input_requests_json) VALUES (?,?,?,?,?,?,?,?,?,?)",
                      (task_id, "working", "queued", now, now, 300000, 250, None, None, None))
        threading.Thread(target=self._run_job, args=(task_id, session, prompt, model, max_tokens, trace_ctx), daemon=True).start()
        result = {"resultType": "task", "taskId": task_id, "status": "working", "statusMessage": "queued", "createdAt": now, "lastUpdatedAt": now, "ttlMs": 300000, "pollIntervalMs": 250}
        self._record_span("tools/call", trace_ctx, start_ns, {"gen_ai.operation.name": "execute_tool", "mcp.tool.name": "holoio_long_job", "mcp.method.name": "tools/call", "mcp.protocol.version": PROTOCOL_VERSION, "mcp.result_type": "task", "mcp.task.id": task_id})
        return 200, None, result

    def _tool_openapi_call(self, args: dict):
        from urllib.parse import quote, urlencode, urljoin, urlparse
        try:
            doc_url = str(args.get("url") or "").strip()
            operation = str(args.get("operation") or "").strip()
            params = args.get("params") if isinstance(args.get("params"), dict) else {}
            body = args.get("body")
            if not doc_url or not operation:
                raise ValueError("url and operation are required")
            verify_public_url(doc_url)
            doc = self._openapi_cache.get(doc_url)
            if doc is None:
                req = urllib.request.Request(doc_url, headers={"User-Agent": "HoloIO-MCP/0.50", "Accept": "application/json"})
                with urllib.request.urlopen(req, timeout=15) as r:
                    raw = r.read(1_500_000)
                doc = json.loads(raw)
                if not isinstance(doc, dict) or not isinstance(doc.get("paths"), dict):
                    raise ValueError("document is not an OpenAPI 3 document with paths")
                self._openapi_cache[doc_url] = doc
            found = None
            for pth, ops in doc["paths"].items():
                if not isinstance(ops, dict):
                    continue
                for m, op in ops.items():
                    if not isinstance(op, dict):
                        continue
                    if op.get("operationId") and op["operationId"] == operation:
                        found = (m.lower(), pth, op); break
                    if " " in operation:
                        om, opath = operation.split(" ", 1)
                        if om.upper() == m.upper() and opath.strip() == pth:
                            found = (m.lower(), pth, op); break
                    elif operation == pth and m.lower() == "get":
                        found = ("get", pth, op); break
                if found:
                    break
            if not found:
                raise ValueError("operation not found in OpenAPI document: " + operation)
            method, pth, op = found
            base = ""
            servers = doc.get("servers")
            if isinstance(servers, list) and servers and isinstance(servers[0], dict) and servers[0].get("url"):
                base = str(servers[0]["url"])
                if base.startswith("/"):
                    u0 = urlparse(doc_url)
                    base = u0.scheme + "://" + u0.netloc + base
            if not base:
                u0 = urlparse(doc_url)
                base = u0.scheme + "://" + u0.netloc
            remaining = dict(params)
            import re as _re
            def _sub(mo):
                k = mo.group(1)
                if k not in remaining:
                    raise ValueError("missing path param: " + k)
                v = remaining.pop(k)
                return quote(str(v), safe="")
            filled = _re.sub(r"\{([^}]+)\}", _sub, pth)
            full = base.rstrip("/") + filled
            req_body = None
            if method in ("get", "delete", "head"):
                if remaining:
                    full += "?" + urlencode(remaining)
            else:
                if body is None and remaining:
                    body = remaining
                if body is not None:
                    req_body = json.dumps(body).encode("utf-8")
            verify_public_url(full)
            req = urllib.request.Request(full, data=req_body, method=method.upper(), headers={"User-Agent": "HoloIO-MCP/0.50", "Accept": "application/json", "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=20) as r:
                status = r.status
                ct = (r.headers.get("Content-Type") or "").split(";")[0].strip()
                raw = r.read(600_000)
            try:
                parsed = json.loads(raw) if ("json" in ct or not ct) else raw.decode("utf-8", "replace")[:4000]
            except Exception:
                parsed = raw.decode("utf-8", "replace")[:4000]
            structured = {"status": status, "url": full, "operation": op.get("operationId") or operation, "response": parsed}
            return {"resultType": "complete", "content": [{"type": "text", "text": json.dumps(structured, separators=(",", ":"))[:3000]}], "structuredContent": structured, "isError": False}
        except Exception as e:
            return {"resultType": "complete", "content": [{"type": "text", "text": "openapi call failed: " + str(e)[:300]}], "isError": True}

    def _call_tool(self, params: dict, session: str, caps: dict, trace_ctx: dict, start_ns: int):
        name = params.get("name")
        if not isinstance(name, str) or not name:
            return 400, self._error_obj(None, -32602, "Invalid params: name is required"), None
        args = params.get("arguments")
        if args is None:
            args = {}
        if not isinstance(args, dict):
            return 400, self._error_obj(None, -32602, "Invalid params: arguments must be an object"), None
        known = {t["name"] for t in TOOLS}
        if name not in known:
            return 400, self._error_obj(None, -32602, f"Unknown tool: {name}"), None
        if name == "holoio_openapi_call":
            res = self._tool_openapi_call(args)
            self._record_span("tools/call", trace_ctx, start_ns, {"gen_ai.operation.name": "execute_tool", "mcp.tool.name": name, "mcp.method.name": "tools/call", "mcp.protocol.version": PROTOCOL_VERSION, "mcp.result_type": "complete", "mcp.is_error": bool(res.get("isError"))})
            return 200, None, res
        if name == "holoio_confirm":
            return self._tool_holoio_confirm(params, session, caps, trace_ctx, start_ns)
        if name == "holoio_draft":
            return self._tool_holoio_draft(params, session, caps, trace_ctx, start_ns)
        if name == "holoio_long_job":
            return self._tool_holoio_long_job(params, session, caps, trace_ctx, start_ns)
        if name in ("holoio_models", "holoio_pricing", "holoio_bench"):
            try:
                kind = {"holoio_models": "models", "holoio_pricing": "pricing", "holoio_bench": "bench"}[name]
                summary = self._remote_summary(kind)
                if name == "holoio_bench":
                    lim = max(1, min(int(args.get("limit") or 8), 50))
                    summary["row_names"] = (summary.get("row_names") or [])[:lim]
                text = json.dumps(summary, separators=(",", ":"))
                res = {"resultType": "complete", "content": [{"type": "text", "text": text}], "structuredContent": summary, "isError": False}
            except Exception as e:
                res = {"resultType": "complete", "content": [{"type": "text", "text": "upstream error: " + str(e)[:300]}], "isError": True}
            self._record_span("tools/call", trace_ctx, start_ns, {"gen_ai.operation.name": "execute_tool", "mcp.tool.name": name, "mcp.method.name": "tools/call", "mcp.protocol.version": PROTOCOL_VERSION, "mcp.result_type": "complete"})
            return 200, None, res
        if name == "holoio_ui_bench":
            try:
                b = self._remote_summary("bench")
                text = f"HoloIO bench cycle {b.get('cycle_id')} items_scored={b.get('items_scored')} rows={b.get('row_count')} (first-party, canonical=false)"
            except Exception as e:
                b = {"error": str(e)[:200]}
                text = "bench fetch failed: " + str(e)[:200]
            res = {"resultType": "complete", "content": [{"type": "text", "text": text}, {"type": "resource_link", "uri": "ui://holoio/bench.html", "name": "HoloIO bench app", "mimeType": "text/html;profile=mcp-app"}],
                   "structuredContent": b, "isError": False, "_meta": {"ui": {"resourceUri": "ui://holoio/bench.html"}}}
            self._record_span("tools/call", trace_ctx, start_ns, {"gen_ai.operation.name": "execute_tool", "mcp.tool.name": name, "mcp.method.name": "tools/call", "mcp.protocol.version": PROTOCOL_VERSION, "mcp.result_type": "complete"})
            return 200, None, res
        # holoio_chat
        prompt = str(args.get("prompt") or "").strip()
        if not prompt:
            return 400, self._error_obj(None, -32602, "Invalid params: prompt is required"), None
        model = str(args.get("model") or DEFAULT_MODEL)
        system = args.get("system")
        max_tokens = int(args.get("max_tokens") or 128)
        res, attrs = self._call_chat(session, model, prompt, system, max_tokens, trace_ctx, "holoio_chat", start_ns)
        self._record_span("tools/call", trace_ctx, start_ns, {**attrs, "mcp.tool.name": "holoio_chat", "mcp.method.name": "tools/call", "mcp.protocol.version": PROTOCOL_VERSION})
        return 200, None, res

    # ---------------- dispatch ----------------
    def _resources(self) -> list[dict]:
        return [
            {"uri": "holoio://openapi.json", "name": "HoloIO OpenAPI 3.1", "description": "Live OpenAPI 3.1 description of HoloIO routes", "mimeType": "application/json"},
            {"uri": "holoio://pricing", "name": "HoloIO live pricing", "description": "Live micro-USD pricing quote document", "mimeType": "application/json"},
            {"uri": "ui://holoio/bench.html", "name": "HoloIO bench app", "description": "Interactive MCP App showing the live HoloIO bench snapshot", "mimeType": "text/html;profile=mcp-app",
             "icons": [{"src": "https://rpc.holosol.xyz/favicon.ico", "mimeType": "image/x-icon"}],
             "_meta": {"ui": {"csp": {"connectDomains": ["https://rpc.holosol.xyz"], "resourceDomains": ["https://rpc.holosol.xyz"]}, "prefersBorder": True}}},
        ]

    def _resource_read(self, uri: str):
        if uri == "ui://holoio/bench.html":
            return {"contents": [{"uri": uri, "mimeType": "text/html;profile=mcp-app", "text": BENCH_APP_HTML}], "ttlMs": 60000, "cacheScope": "public"}, None
        if uri == "holoio://openapi.json":
            try:
                req = urllib.request.Request(self.base_url + "/holoio/openapi.json", headers={"User-Agent": "HoloIO-MCP/0.50"})
                with urllib.request.urlopen(req, timeout=12) as r:
                    text = r.read().decode("utf-8", "replace")
                return {"contents": [{"uri": uri, "mimeType": "application/json", "text": text}], "ttlMs": 60000, "cacheScope": "public"}, None
            except Exception as e:
                return None, self._error_obj(None, -32603, "Failed to fetch openapi: " + str(e)[:200])
        if uri == "holoio://pricing":
            try:
                _, j = http_json(self.base_url + "/holoio/v1/pricing")
                return {"contents": [{"uri": uri, "mimeType": "application/json", "text": json.dumps(j, separators=(",", ":"))}], "ttlMs": 15000, "cacheScope": "public"}, None
            except Exception as e:
                return None, self._error_obj(None, -32603, "Failed to fetch pricing: " + str(e)[:200])
        return None, self._error_obj(None, -32602, f"Resource not found: {uri}")

    def handle_message(self, msg, http_headers: dict | None = None, session: str = "", transport: str = "http"):
        """Returns (http_status, response_dict_or_None)."""
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
            return 400, self._error_obj(msg.get("id") if isinstance(msg, dict) else None, -32600, "Invalid Request")
        msg_id = msg.get("id")
        is_notification = "id" not in msg
        if not is_notification and (msg_id is None or isinstance(msg_id, (dict, list, bool))):
            return 400, self._error_obj(None, -32600, "Invalid Request: id must be a string or integer")
        method = msg["method"]
        params = msg.get("params")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return 400, self._error_obj(msg_id, -32602, "Invalid params: must be an object")
        if is_notification:
            return 202, None
        meta = params.get("_meta")
        if not isinstance(meta, dict):
            return 400, self._error_obj(msg_id, -32602, "Invalid params: _meta is required")
        pv = meta.get("io.modelcontextprotocol/protocolVersion")
        caps = meta.get("io.modelcontextprotocol/clientCapabilities")
        if not isinstance(pv, str) or not isinstance(caps, dict):
            return 400, self._error_obj(msg_id, -32602, "Invalid params: _meta requires io.modelcontextprotocol/protocolVersion and io.modelcontextprotocol/clientCapabilities")
        if pv not in SUPPORTED_VERSIONS:
            return 400, self._error_obj(msg_id, -32022, "Unsupported protocol version", {"supported": SUPPORTED_VERSIONS, "requested": pv})
        if transport == "http":
            h = {str(k).lower(): str(v) for k, v in (http_headers or {}).items()}
            hv = h.get("mcp-protocol-version")
            if not hv:
                return 400, self._error_obj(msg_id, -32020, "Header mismatch: missing MCP-Protocol-Version header")
            if hv != pv:
                return 400, self._error_obj(msg_id, -32020, f"Header mismatch: MCP-Protocol-Version header '{hv}' does not match body value '{pv}'")
            hm = h.get("mcp-method")
            if not hm:
                return 400, self._error_obj(msg_id, -32020, "Header mismatch: missing Mcp-Method header")
            if hm != method:
                return 400, self._error_obj(msg_id, -32020, f"Header mismatch: Mcp-Method header '{hm}' does not match body value '{method}'")
            if method in ("tools/call", "resources/read", "prompts/get"):
                expected = params.get("name") if method in ("tools/call", "prompts/get") else params.get("uri")
                encoded_name = h.get("mcp-name")
                if encoded_name is None:
                    return 400, self._error_obj(msg_id, -32020, "Header mismatch: missing Mcp-Name header")
                decoded = encoded_name
                if encoded_name.startswith("=?base64?") and encoded_name.endswith("?="):
                    try:
                        decoded = base64.b64decode(encoded_name[len("=?base64?"):-2]).decode("utf-8")
                    except Exception:
                        return 400, self._error_obj(msg_id, -32020, "Header mismatch: invalid base64 Mcp-Name header")
                if decoded != expected:
                    return 400, self._error_obj(msg_id, -32020, f"Header mismatch: Mcp-Name header value '{decoded}' does not match body value '{expected}'")
        trace_ctx, terr = self._parse_traceparent(meta.get("traceparent"), meta)
        if terr:
            return 400, self._error_obj(msg_id, -32602, terr)
        start_ns = time.time_ns()
        # inject trace ctx into error responses later if needed; errors keep plain shape
        def with_id(resp: dict) -> tuple[int, dict]:
            if resp.get("jsonrpc") == "2.0" and "result" in resp:
                return 200, resp
            return 400, resp
        if method == "server/discover":
            result = {
                "supportedVersions": SUPPORTED_VERSIONS,
                "capabilities": {
                    "tools": {"listChanged": False},
                    "resources": {"subscribe": False, "listChanged": False},
                    "prompts": {"listChanged": False},
                    "extensions": {"io.modelcontextprotocol/tasks": {}, "io.modelcontextprotocol/ui": {}},
                },
                "instructions": "HoloIO stateless MCP server: tools, resources, prompts, MRTR elicitation, tasks extension, MCP Apps UI resource, OpenTelemetry traceparent in _meta.",
                "ttlMs": 3600000, "cacheScope": "public",
            }
            self._record_span("server/discover", trace_ctx, start_ns, {"mcp.method.name": method, "mcp.protocol.version": PROTOCOL_VERSION})
            return 200, self._result(msg_id, result, trace_ctx)
        if method == "tools/list":
            result = {"tools": sorted(TOOLS, key=lambda t: t["name"]), "ttlMs": 60000, "cacheScope": "public"}
            self._record_span("tools/list", trace_ctx, start_ns, {"mcp.method.name": method, "mcp.protocol.version": PROTOCOL_VERSION})
            return 200, self._result(msg_id, result, trace_ctx)
        if method == "tools/call":
            status, err, result = self._call_tool(params, session or self.default_session, caps, trace_ctx, start_ns)
            if err is not None:
                err["id"] = msg_id
                return status, err
            return 200, self._result(msg_id, result, trace_ctx)
        if method == "resources/list":
            result = {"resources": self._resources(), "ttlMs": 60000, "cacheScope": "public"}
            self._record_span("resources/list", trace_ctx, start_ns, {"mcp.method.name": method, "mcp.protocol.version": PROTOCOL_VERSION})
            return 200, self._result(msg_id, result, trace_ctx)
        if method == "resources/templates/list":
            result = {"resourceTemplates": [], "ttlMs": 60000, "cacheScope": "public"}
            return 200, self._result(msg_id, result, trace_ctx)
        if method == "resources/read":
            uri = params.get("uri")
            if not isinstance(uri, str) or not uri:
                return 400, self._error_obj(msg_id, -32602, "Invalid params: uri is required")
            result, err = self._resource_read(uri)
            if err is not None:
                err["id"] = msg_id
                return 400, err
            self._record_span("resources/read", trace_ctx, start_ns, {"mcp.method.name": method, "mcp.resource.uri": uri, "mcp.protocol.version": PROTOCOL_VERSION})
            return 200, self._result(msg_id, result, trace_ctx)
        if method == "prompts/list":
            result = {"prompts": [{"name": "holoio_chat", "title": "HoloIO chat prompt", "description": "Prompt template for a HoloIO routed chat call",
                                   "arguments": [{"name": "prompt", "description": "User prompt", "required": True}, {"name": "model", "description": "Routed model id", "required": False}]}],
                      "ttlMs": 60000, "cacheScope": "public"}
            return 200, self._result(msg_id, result, trace_ctx)
        if method == "prompts/get":
            name = params.get("name")
            if name != "holoio_chat":
                return 400, self._error_obj(msg_id, -32602, f"Unknown prompt: {name}")
            pargs = params.get("arguments") or {}
            prompt = str(pargs.get("prompt") or "").strip()
            if not prompt:
                return 400, self._error_obj(msg_id, -32602, "Invalid params: arguments.prompt is required")
            model = str(pargs.get("model") or DEFAULT_MODEL)
            result = {"description": f"HoloIO chat prompt for {model}", "messages": [{"role": "user", "content": {"type": "text", "text": prompt}}], "ttlMs": 60000, "cacheScope": "public"}
            self._record_span("prompts/get", trace_ctx, start_ns, {"mcp.method.name": method, "mcp.prompt.name": name, "mcp.protocol.version": PROTOCOL_VERSION})
            return 200, self._result(msg_id, result, trace_ctx)
        if method == "tasks/get":
            task_id = params.get("taskId")
            if not isinstance(task_id, str) or not task_id:
                return 400, self._error_obj(msg_id, -32602, "Invalid params: taskId is required")
            row = self._task_row(task_id)
            if not row:
                return 400, self._error_obj(msg_id, -32602, f"Unknown task: {task_id}")
            result = {"resultType": "complete", "taskId": row["task_id"], "status": row["status"], "createdAt": row["created_at"], "lastUpdatedAt": row["last_updated_at"],
                      "ttlMs": row["ttl_ms"], "pollIntervalMs": row["poll_interval_ms"]}
            if row["status_message"]:
                result["statusMessage"] = row["status_message"]
            if row["result_json"]:
                result["result"] = json.loads(row["result_json"])
            if row["error_json"]:
                result["error"] = json.loads(row["error_json"])
            if row["input_requests_json"]:
                result["inputRequests"] = json.loads(row["input_requests_json"])
            return 200, self._result(msg_id, result, trace_ctx)
        if method == "tasks/update":
            task_id = params.get("taskId")
            if not isinstance(task_id, str) or not task_id or not isinstance(params.get("inputResponses"), dict):
                return 400, self._error_obj(msg_id, -32602, "Invalid params: taskId and inputResponses are required")
            if not self._task_row(task_id):
                return 400, self._error_obj(msg_id, -32602, f"Unknown task: {task_id}")
            return 200, self._result(msg_id, {"resultType": "complete"}, trace_ctx)
        if method == "tasks/cancel":
            task_id = params.get("taskId")
            if not isinstance(task_id, str) or not task_id:
                return 400, self._error_obj(msg_id, -32602, "Invalid params: taskId is required")
            if not self._task_row(task_id):
                return 400, self._error_obj(msg_id, -32602, f"Unknown task: {task_id}")
            with self._conn() as c:
                c.execute("UPDATE tasks SET status='cancelled', last_updated_at=? WHERE task_id=? AND status IN ('working','input_required')", (iso_now(), task_id))
            return 200, self._result(msg_id, {"resultType": "complete"}, trace_ctx)
        return 404, self._error_obj(msg_id, -32601, f"Method not found: {method}")

    # ---------------- HTTP transport ----------------
    def server_card(self) -> dict:
        return {
            "$schema": "https://static.modelcontextprotocol.io/schemas/v1/server-card.schema.json",
            "version": "1.0", "protocolVersion": PROTOCOL_VERSION,
            "serverInfo": SERVER_INFO,
            "description": "HoloIO stateless MCP 2026-07-28 server: routed model chat with paid receipts, live bench/models/pricing tools, MRTR elicitation, tasks extension, MCP Apps UI resource.",
            "websiteUrl": "https://holoio.app",
            "transport": {"type": "streamable-http", "endpoint": self.base_url + "/holoio/mcp"},
            "capabilities": {"tools": {"listChanged": False}, "resources": {"subscribe": False, "listChanged": False}, "prompts": {"listChanged": False},
                             "extensions": {"io.modelcontextprotocol/tasks": {}, "io.modelcontextprotocol/ui": {}}},
            "remotes": [{"type": "streamable-http", "url": self.base_url + "/holoio/mcp", "supportedProtocolVersions": SUPPORTED_VERSIONS}],
            "authentication": "HoloSol prepaid key via Authorization: Bearer hs_... for paid tools; discovery and read-only tools need no key",
        }

    def handle_http(self, method: str, path: str, headers: dict, body: bytes) -> tuple[int, dict, bytes]:
        p = path.split("?", 1)[0]
        h = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
        if p == "/holoio/mcp/server-card.json":
            if method not in ("GET", "HEAD"):
                return 405, {"Allow": "GET"}, json.dumps(self._error_obj(None, -32600, "Method not allowed")).encode()
            return 200, {"Content-Type": "application/mcp-server-card+json; charset=utf-8"}, json.dumps(self.server_card(), indent=1).encode()
        if p == "/holoio/mcp/spans":
            if method != "GET":
                return 405, {"Allow": "GET"}, json.dumps(self._error_obj(None, -32600, "Method not allowed")).encode()
            return 200, {"Content-Type": "application/json; charset=utf-8"}, json.dumps({"spans": self.recent_spans(50), "count": len(self.recent_spans(50))}).encode()
        if p != "/holoio/mcp":
            return 404, {"Content-Type": "application/json"}, json.dumps(self._error_obj(None, -32601, "Not found")).encode()
        if method != "POST":
            return 405, {"Allow": "POST", "Content-Type": "application/json"}, json.dumps(self._error_obj(None, -32600, "Method not allowed: use POST on the MCP endpoint")).encode()
        origin = h.get("origin")
        if origin:
            allowed = {self.base_url, "https://holoio.app", "http://localhost:3000", "http://127.0.0.1:3000"}
            if origin.rstrip("/") not in allowed:
                return 403, {"Content-Type": "application/json"}, json.dumps(self._error_obj(None, -32600, "Forbidden: invalid Origin header")).encode()
        try:
            msg = json.loads(body.decode("utf-8"))
        except Exception as e:
            return 400, {"Content-Type": "application/json"}, json.dumps(self._error_obj(None, -32700, "Parse error: " + str(e)[:120])).encode()
        session = ""
        auth = h.get("authorization") or ""
        if auth.lower().startswith("bearer "):
            tok = auth.split(" ", 1)[1].strip()
            if SESSION_RE.match(tok):
                session = tok
        if not session:
            xs = h.get("x-holosol-session") or ""
            if SESSION_RE.match(xs.strip()):
                session = xs.strip()
        if not session:
            session = self.default_session
        status, resp = self.handle_message(msg, http_headers=h, session=session, transport="http")
        if resp is None:
            return status, {}, b""
        return status, {"Content-Type": "application/json; charset=utf-8"}, json.dumps(resp, separators=(",", ":")).encode()
