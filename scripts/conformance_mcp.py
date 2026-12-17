#!/usr/bin/env python3
"""HoloIO MCP 2026-07-28 conformance (Streamable HTTP live + stdio subprocess).

Verifies stateless request metadata, Streamable HTTP header validation
(-32020), version rejection (-32022), missing capability (-32021), unknown
method 404/-32601, server/discover, tools/list cache TTL + determinism,
tools/call, resources/prompts with ttlMs/cacheScope, MRTR input_required retry
with signed requestState, tasks extension polling/tasks-update/cancel, MCP Apps
UI resource, and OpenTelemetry traceparent propagation + GenAI spans.
"""
from __future__ import annotations

import base64  # noqa: F401
import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
BASE = os.environ.get("HOLOIO_MCP_BASE", "https://rpc.holosol.xyz")
MCP = BASE + "/holoio/mcp"
KEY = pathlib.Path("/tmp/recovered_key.txt").read_text().strip()


def raw_post(url: str, body, headers: dict | None = None, method: str = "POST"):
    h = {"User-Agent": "holoio-mcp-conformance/1", "Accept": "application/json, text/event-stream"}
    if body is not None:
        h["Content-Type"] = "application/json"
    if headers:
        h.update(headers)
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()


def meta(caps=None, extra=None, pv="2026-07-28"):
    m = {"io.modelcontextprotocol/protocolVersion": pv, "io.modelcontextprotocol/clientCapabilities": caps or {},
         "io.modelcontextprotocol/clientInfo": {"name": "holoio-conformance", "version": "1.0"}}
    if extra:
        m.update(extra)
    return m


def call(method: str, params: dict | None = None, msg_id=1, session: str | None = None, headers: dict | None = None,
         caps=None, meta_extra=None, pv="2026-07-28"):
    params = dict(params or {})
    params["_meta"] = meta(caps, meta_extra, pv)
    h = {"MCP-Protocol-Version": pv, "Mcp-Method": method}
    if method in ("tools/call", "prompts/get") and "name" in params:
        h["Mcp-Name"] = str(params["name"])
    if method == "resources/read" and "uri" in params:
        h["Mcp-Name"] = str(params["uri"])
    if session:
        h["Authorization"] = "Bearer " + session
    if headers:
        h.update(headers)
    st, hdrs, raw = raw_post(MCP, {"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params}, h)
    try:
        j = json.loads(raw) if raw else None
    except Exception:
        j = {"_raw": raw[:300].decode("utf-8", "replace")}
    return st, hdrs, j


def _verify_receipt(hdr: str | None, rawb: bytes):
    import base64 as _b64
    import hashlib as _hl
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    if not hdr or not hdr.startswith("hr1."):
        return {"ok": False}
    pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())["public_key_hex"]))
    try:
        _, kid, pb64, sb64 = hdr.split(".")
        pad = lambda x: x + "=" * (-len(x) % 4)  # noqa: E731
        pub.verify(_b64.urlsafe_b64decode(pad(sb64)), f"hr1.{kid}.{pb64}".encode())
        rc = json.loads(_b64.urlsafe_b64decode(pad(pb64)))
        return {"ok": rc.get("body") == _hl.sha256(rawb).hexdigest() and rc.get("slot", 0) > 0, "slot": rc.get("slot"), "kid": kid}
    except Exception:
        return {"ok": False}


def main() -> int:
    ev = {"schema": "holoio/mcp-2026-07-28-conformance/1", "generated_unix": int(time.time()), "endpoint": MCP, "checks": {}, "details": {}}
    c = ev["checks"]

    def pj(rawb):
        try:
            return json.loads(rawb) if rawb else {}
        except Exception:
            return {}

    # server card
    st, h, raw = raw_post(BASE + "/holoio/mcp/server-card.json", None, method="GET")
    card = json.loads(raw) if st == 200 else {}
    ev["details"]["server_card"] = {"status": st, "protocolVersion": card.get("protocolVersion"), "endpoint": (card.get("transport") or {}).get("endpoint")}
    c["server_card_2026_07_28"] = st == 200 and card.get("protocolVersion") == "2026-07-28" and (card.get("transport") or {}).get("endpoint", "").endswith("/holoio/mcp")

    # GET/DELETE transport rules
    st_get, h_get, _ = raw_post(MCP, None, method="GET")
    st_del, h_del, _ = raw_post(MCP, None, method="DELETE")
    ev["details"]["get_delete"] = {"get": st_get, "delete": st_del, "session_header_present": any("mcp-session-id" in k for k in (h_get.keys() | h_del.keys()))}
    c["get_delete_405_no_session"] = st_get == 405 and st_del == 405 and not any("mcp-session-id" in k for k in (h_get.keys() | h_del.keys()))

    # missing headers -> -32020
    st, h, raw = raw_post(MCP, {"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": {"_meta": meta()}}, {"Accept": "application/json, text/event-stream", "Content-Type": "application/json", "Mcp-Method": "server/discover"})
    j = pj(raw)
    ev["details"]["missing_version_header"] = {"status": st, "error": (j or {}).get("error")}
    c["header_missing_returns_32020"] = st == 400 and (j or {}).get("error", {}).get("code") == -32020

    st, h, j = call("server/discover", headers={"MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "tools/list"})
    ev["details"]["method_mismatch"] = {"status": st, "error": (j or {}).get("error")}
    c["method_mismatch_returns_32020"] = st == 400 and (j or {}).get("error", {}).get("code") == -32020

    st, h, j = call("server/discover", pv="1900-01-01")
    ev["details"]["unsupported_version"] = {"status": st, "error": (j or {}).get("error")}
    c["unsupported_version_returns_32022"] = st == 400 and (j or {}).get("error", {}).get("code") == -32022 and "2026-07-28" in ((j or {}).get("error", {}).get("data", {}).get("supported") or [])

    # missing _meta
    st, h, raw = raw_post(MCP, {"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": {}}, {"Accept": "application/json, text/event-stream", "Content-Type": "application/json", "MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "server/discover"})
    j = pj(raw)
    ev["details"]["missing_meta"] = {"status": st, "error": (j or {}).get("error")}
    c["missing_meta_returns_32602"] = st == 400 and (j or {}).get("error", {}).get("code") == -32602

    # origin validation
    st_bad, _, _ = raw_post(MCP, {"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": {"_meta": meta()}},
                            {"Accept": "application/json, text/event-stream", "Content-Type": "application/json", "MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "server/discover", "Origin": "https://evil.example"})
    st_ok, h_ok, raw_ok = raw_post(MCP, {"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": {"_meta": meta()}},
                                    {"Accept": "application/json, text/event-stream", "Content-Type": "application/json", "MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "server/discover", "Origin": BASE})
    ev["details"]["origin"] = {"bad": st_bad, "good": st_ok}
    c["origin_validation"] = st_bad == 403 and st_ok == 200
    rec = _verify_receipt(h_ok.get("x-holo-receipt"), raw_ok)
    ev["details"]["mcp_hr1_receipt"] = rec
    c["mcp_hr1_receipt_verified"] = rec.get("ok") is True

    # server/discover with traceparent
    tp = "00-0af7651916cd43dd8448eb211c80319c-00f067aa0ba902b7-01"
    st, h, j = call("server/discover", msg_id="discover-1", meta_extra={"traceparent": tp, "tracestate": "holoio=test", "baggage": "env=conformance"})
    r = (j or {}).get("result") or {}
    child_tp = ((r.get("_meta") or {}).get("traceparent")) or ""
    ev["details"]["discover"] = {"status": st, "result": r, "child_traceparent": child_tp, "session_header_present": any("mcp-session-id" in k for k in h)}
    c["discover_ok"] = st == 200 and r.get("resultType") == "complete" and r.get("supportedVersions") == ["2026-07-28"] and r.get("ttlMs", 0) > 0 and r.get("cacheScope") == "public"
    c["discover_capabilities_extensions"] = all(k in (r.get("capabilities") or {}) for k in ("tools", "resources", "prompts")) and "io.modelcontextprotocol/tasks" in ((r.get("capabilities") or {}).get("extensions") or {}) and "io.modelcontextprotocol/ui" in ((r.get("capabilities") or {}).get("extensions") or {})
    c["discover_server_info"] = ((r.get("_meta") or {}).get("io.modelcontextprotocol/serverInfo") or {}).get("name") == "holoio"
    c["discover_stateless_no_session"] = not any("mcp-session-id" in k for k in h)

    # OTel traceparent propagation
    c["traceparent_child_span_echo"] = child_tp.startswith("00-0af7651916cd43dd8448eb211c80319c-") and child_tp != tp and ((r.get("_meta") or {}).get("tracestate") == "holoio=test") and ((r.get("_meta") or {}).get("baggage") == "env=conformance")
    st, h, j = call("server/discover", meta_extra={"traceparent": "not-a-traceparent"})
    ev["details"]["bad_traceparent"] = {"status": st, "error": (j or {}).get("error")}
    c["bad_traceparent_rejected"] = st == 400 and (j or {}).get("error", {}).get("code") == -32602

    # initialize not supported (stateless revision, unknown method -> 404 -32601)
    st, h, j = call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "legacy", "version": "1"}})
    ev["details"]["initialize"] = {"status": st, "error": (j or {}).get("error")}
    c["no_initialize_handshake_404_32601"] = st == 404 and (j or {}).get("error", {}).get("code") == -32601

    # tools/list deterministic + cache TTL
    st1, _, j1 = call("tools/list", msg_id=2)
    st2, _, j2 = call("tools/list", msg_id=3)
    r1 = (j1 or {}).get("result") or {}
    names1 = [t.get("name") for t in (r1.get("tools") or [])]
    names2 = [t.get("name") for t in ((j2 or {}).get("result") or {}).get("tools") or []]
    ev["details"]["tools_list"] = {"status": st1, "ttlMs": r1.get("ttlMs"), "cacheScope": r1.get("cacheScope"), "names": names1}
    c["tools_list_cache_fields"] = st1 == 200 and r1.get("resultType") == "complete" and r1.get("ttlMs", 0) > 0 and r1.get("cacheScope") == "public"
    c["tools_list_deterministic"] = names1 == names2 == sorted(names1) and len(names1) >= 7
    c["tools_list_expected"] = all(n in names1 for n in ("holoio_chat", "holoio_confirm", "holoio_draft", "holoio_long_job", "holoio_ui_bench", "holoio_models", "holoio_pricing", "holoio_bench", "holoio_openapi_call"))
    ui_tool = next((t for t in (r1.get("tools") or []) if t.get("name") == "holoio_ui_bench"), {})
    c["tools_list_apps_resource_uri"] = ((ui_tool.get("_meta") or {}).get("ui") or {}).get("resourceUri") == "ui://holoio/bench.html"

    # tools/call Mcp-Name mismatch
    st, h, j = call("tools/call", {"name": "holoio_models", "arguments": {}}, headers={"Mcp-Name": "wrong_tool"})
    ev["details"]["name_mismatch"] = {"status": st, "error": (j or {}).get("error")}
    c["name_mismatch_returns_32020"] = st == 400 and (j or {}).get("error", {}).get("code") == -32020

    # read-only live tools
    st, h, j = call("tools/call", {"name": "holoio_models", "arguments": {}}, msg_id=4)
    r = (j or {}).get("result") or {}
    sc = r.get("structuredContent") or {}
    ev["details"]["models_tool"] = {"status": st, "resultType": r.get("resultType"), "count": sc.get("count"), "isError": r.get("isError")}
    c["tool_models_ok"] = st == 200 and r.get("resultType") == "complete" and sc.get("count", 0) >= 30 and r.get("isError") is False

    st, h, j = call("tools/call", {"name": "holoio_pricing", "arguments": {}}, msg_id=5)
    sc = ((j or {}).get("result") or {}).get("structuredContent") or {}
    ev["details"]["pricing_tool"] = {"status": st, "model_count": sc.get("model_count"), "base_micro_usd": sc.get("base_micro_usd")}
    c["tool_pricing_ok"] = st == 200 and sc.get("model_count", 0) >= 30 and int(sc.get("base_micro_usd") or 0) > 0

    st, h, j = call("tools/call", {"name": "holoio_bench", "arguments": {"limit": 5}}, msg_id=6)
    sc = ((j or {}).get("result") or {}).get("structuredContent") or {}
    ev["details"]["bench_tool"] = {"status": st, "cycle_id": sc.get("cycle_id"), "row_count": sc.get("row_count"), "row_names": sc.get("row_names")}
    c["tool_bench_ok"] = st == 200 and bool(sc.get("cycle_id")) and int(sc.get("row_count") or 0) > 0 and len(sc.get("row_names") or []) <= 5

    st, h, j = call("tools/call", {"name": "no_such_tool", "arguments": {}}, msg_id=7)
    ev["details"]["unknown_tool"] = {"status": st, "error": (j or {}).get("error")}
    c["unknown_tool_32602"] = st == 400 and (j or {}).get("error", {}).get("code") == -32602

    # resources
    st, _, j = call("resources/list", msg_id=8)
    r = (j or {}).get("result") or {}
    uris = [x.get("uri") for x in (r.get("resources") or [])]
    ui_res = next((x for x in (r.get("resources") or []) if x.get("uri") == "ui://holoio/bench.html"), {})
    ev["details"]["resources_list"] = {"status": st, "uris": uris, "ttlMs": r.get("ttlMs"), "cacheScope": r.get("cacheScope")}
    c["resources_list_ok"] = st == 200 and "ui://holoio/bench.html" in uris and r.get("ttlMs", 0) > 0 and r.get("cacheScope") == "public"
    c["resource_app_ui_metadata"] = ui_res.get("mimeType") == "text/html;profile=mcp-app" and bool(((ui_res.get("_meta") or {}).get("ui") or {}).get("csp"))

    st, _, j = call("resources/read", {"uri": "ui://holoio/bench.html"}, msg_id=9)
    r = (j or {}).get("result") or {}
    cont = (r.get("contents") or [{}])[0]
    ev["details"]["resource_read_app"] = {"status": st, "mimeType": cont.get("mimeType"), "bytes": len(cont.get("text") or ""), "ttlMs": r.get("ttlMs"), "cacheScope": r.get("cacheScope")}
    c["resource_read_app_ok"] = st == 200 and r.get("resultType") == "complete" and cont.get("mimeType") == "text/html;profile=mcp-app" and "HoloIO live bench" in (cont.get("text") or "") and r.get("ttlMs", 0) > 0 and r.get("cacheScope") == "public"

    st, _, j = call("resources/read", {"uri": "holoio://does-not-exist"}, msg_id=10)
    ev["details"]["resource_not_found"] = {"status": st, "error": (j or {}).get("error")}
    c["resource_not_found_32602"] = st == 400 and (j or {}).get("error", {}).get("code") == -32602

    st, _, j = call("resources/templates/list", msg_id=11)
    r = (j or {}).get("result") or {}
    c["resource_templates_cache_fields"] = st == 200 and r.get("ttlMs", 0) > 0 and r.get("cacheScope") == "public"

    # prompts
    st, _, j = call("prompts/list", msg_id=12)
    r = (j or {}).get("result") or {}
    c["prompts_list_ok"] = st == 200 and any(p.get("name") == "holoio_chat" for p in (r.get("prompts") or [])) and r.get("ttlMs", 0) > 0 and r.get("cacheScope") == "public"
    st, _, j = call("prompts/get", {"name": "holoio_chat", "arguments": {"prompt": "Say hello", "model": "holowire-qwen3.5-9b"}}, msg_id=13)
    r = (j or {}).get("result") or {}
    c["prompts_get_ok"] = st == 200 and r.get("resultType") == "complete" and ((r.get("messages") or [{}])[0].get("content") or {}).get("text") == "Say hello"

    # MRTR
    st, _, j = call("tools/call", {"name": "holoio_confirm", "arguments": {"action": "deploy bench"}}, msg_id=14, session=KEY)
    ev["details"]["mrtr_no_capability"] = {"status": st, "error": (j or {}).get("error")}
    c["mrtr_missing_elicitation_capability_32021"] = st == 400 and (j or {}).get("error", {}).get("code") == -32021 and "elicitation" in (((j or {}).get("error", {}).get("data") or {}).get("requiredCapabilities") or [])

    st, _, j = call("tools/call", {"name": "holoio_confirm", "arguments": {"action": "deploy bench"}}, msg_id=15, session=KEY, caps={"elicitation": {}})
    r = (j or {}).get("result") or {}
    reqs = r.get("inputRequests") or {}
    state = r.get("requestState")
    ev["details"]["mrtr_initial"] = {"status": st, "resultType": r.get("resultType"), "inputRequests_keys": list(reqs.keys()), "has_state": bool(state)}
    c["mrtr_initial_input_required"] = st == 200 and r.get("resultType") == "input_required" and (reqs.get("confirm_action") or {}).get("method") == "elicitation/create" and bool(state)

    st_bad, _, j_bad = call("tools/call", {"name": "holoio_confirm", "arguments": {"action": "deploy bench"}, "inputResponses": {"confirm_action": {"action": "accept", "content": {"confirm": True}}}, "requestState": (state or "")[:-2] + "xx"}, msg_id=16, session=KEY, caps={"elicitation": {}})
    ev["details"]["mrtr_tampered_state"] = {"status": st_bad, "error": (j_bad or {}).get("error")}
    c["mrtr_tampered_state_rejected"] = st_bad == 400 and (j_bad or {}).get("error", {}).get("code") == -32602

    st, _, j = call("tools/call", {"name": "holoio_confirm", "arguments": {"action": "deploy bench"}, "inputResponses": {"confirm_action": {"action": "accept", "content": {"confirm": True}}}, "requestState": state}, msg_id=17, session=KEY, caps={"elicitation": {}})
    r = (j or {}).get("result") or {}
    sc = r.get("structuredContent") or {}
    ev["details"]["mrtr_retry"] = {"status": st, "resultType": r.get("resultType"), "structuredContent": sc}
    c["mrtr_retry_complete"] = st == 200 and r.get("resultType") == "complete" and sc.get("confirmed") is True and sc.get("action") == "deploy bench"

    # MRTR sampling/createMessage
    st, _, j = call("tools/call", {"name": "holoio_draft", "arguments": {"topic": "HoloIO"}}, msg_id=171, session=KEY)
    ev["details"]["sampling_no_capability"] = {"status": st, "error": (j or {}).get("error")}
    c["sampling_missing_capability_32021"] = st == 400 and (j or {}).get("error", {}).get("code") == -32021 and "sampling" in (((j or {}).get("error", {}).get("data") or {}).get("requiredCapabilities") or [])

    st, _, j = call("tools/call", {"name": "holoio_draft", "arguments": {"topic": "HoloIO"}}, msg_id=172, session=KEY, caps={"sampling": {}})
    r = (j or {}).get("result") or {}
    reqs = r.get("inputRequests") or {}
    sstate = r.get("requestState")
    ev["details"]["sampling_initial"] = {"status": st, "resultType": r.get("resultType"), "inputRequests_keys": list(reqs.keys()), "method": (reqs.get("draft") or {}).get("method")}
    c["sampling_initial_input_required"] = st == 200 and r.get("resultType") == "input_required" and (reqs.get("draft") or {}).get("method") == "sampling/createMessage" and bool(sstate)

    st, _, j = call("tools/call", {"name": "holoio_draft", "arguments": {"topic": "HoloIO"}, "inputResponses": {"draft": {"role": "assistant", "content": {"type": "text", "text": "HoloIO serves exact replay across every caller shape."}, "model": "holowire-qwen3.5-9b", "stopReason": "endTurn"}}, "requestState": sstate}, msg_id=173, session=KEY, caps={"sampling": {}})
    r = (j or {}).get("result") or {}
    sc = r.get("structuredContent") or {}
    ev["details"]["sampling_retry"] = {"status": st, "resultType": r.get("resultType"), "structuredContent": sc}
    c["sampling_retry_complete"] = st == 200 and r.get("resultType") == "complete" and sc.get("draft") == "HoloIO serves exact replay across every caller shape." and sc.get("method") == "sampling/createMessage"

    # tasks extension
    st, _, j = call("tools/call", {"name": "holoio_long_job", "arguments": {"prompt": "Reply with one word: hello", "max_tokens": 16}}, msg_id=18, session=KEY)
    r = (j or {}).get("result") or {}
    ev["details"]["sync_long_job"] = {"status": st, "resultType": r.get("resultType"), "has_structured": bool(r.get("structuredContent"))}
    c["long_job_sync_without_tasks_cap"] = st == 200 and r.get("resultType") == "complete" and bool(((r.get("structuredContent") or {}).get("reply") or "").strip()) and (r.get("structuredContent") or {}).get("receipt_present") is True

    tasks_caps = {"extensions": {"io.modelcontextprotocol/tasks": {}}}
    st, _, j = call("tools/call", {"name": "holoio_long_job", "arguments": {"prompt": "Reply with one word: hello", "max_tokens": 16}}, msg_id=19, session=KEY, caps=tasks_caps)
    r = (j or {}).get("result") or {}
    task_id = r.get("taskId")
    ev["details"]["task_create"] = {"status": st, "result": r}
    c["task_create_result"] = st == 200 and r.get("resultType") == "task" and str(task_id or "").startswith("task_") and r.get("status") in ("working", "completed") and int(r.get("ttlMs") or 0) > 0 and int(r.get("pollIntervalMs") or 0) > 0

    # tasks/update ack
    st_u, _, j_u = call("tasks/update", {"taskId": task_id, "inputResponses": {}}, msg_id=20, caps=tasks_caps)
    r_u = (j_u or {}).get("result") or {}
    c["task_update_ack"] = st_u == 200 and r_u.get("resultType") == "complete"

    final = None
    polls = 0
    deadline = time.time() + 120
    while time.time() < deadline and task_id:
        polls += 1
        st_p, _, j_p = call("tasks/get", {"taskId": task_id}, msg_id=100 + polls, caps=tasks_caps)
        rp = (j_p or {}).get("result") or {}
        if st_p != 200:
            final = {"error_response": j_p}
            break
        if rp.get("status") in ("completed", "failed", "cancelled"):
            final = rp
            break
        time.sleep(0.4)
    ev["details"]["task_final"] = {"polls": polls, "status": (final or {}).get("status"), "has_result": bool((final or {}).get("result"))}
    tr = (final or {}).get("result") or {}
    c["task_poll_completed"] = bool(final) and final.get("status") == "completed" and tr.get("resultType") == "complete" and bool((((tr.get("structuredContent") or {}).get("reply")) or "").strip()) and (tr.get("structuredContent") or {}).get("receipt_present") is True

    st_c, _, j_c = call("tasks/cancel", {"taskId": "task_does_not_exist"}, msg_id=130, caps=tasks_caps)
    c["unknown_task_32602"] = st_c == 400 and (j_c or {}).get("error", {}).get("code") == -32602

    # cancel race on a fresh task
    st_c2, _, j_c2 = call("tools/call", {"name": "holoio_long_job", "arguments": {"prompt": "Reply with one word: hello", "max_tokens": 16}}, msg_id=131, session=KEY, caps=tasks_caps)
    tid2 = ((j_c2 or {}).get("result") or {}).get("taskId")
    st_can, _, j_can = call("tasks/cancel", {"taskId": tid2}, msg_id=132, caps=tasks_caps)
    r_can = (j_can or {}).get("result") or {}
    st_get2, _, j_get2 = call("tasks/get", {"taskId": tid2}, msg_id=133, caps=tasks_caps)
    st2 = ((j_get2 or {}).get("result") or {}).get("status")
    ev["details"]["task_cancel"] = {"cancel_status": st_can, "cancel_result": r_can.get("resultType"), "task_status_after": st2}
    c["task_cancel_ack"] = st_can == 200 and r_can.get("resultType") == "complete" and st2 in ("cancelled", "completed")

    # OTel spans endpoint
    st, h, raw = raw_post(BASE + "/holoio/mcp/spans", None, method="GET")
    spj = json.loads(raw) if st == 200 else {}
    spans = spj.get("spans") or []
    trace_spans = [s for s in spans if s.get("trace_id") == "0af7651916cd43dd8448eb211c80319c"]
    chat_spans = [s for s in spans if (s.get("attributes") or {}).get("gen_ai.operation.name") == "chat"]
    ev["details"]["spans"] = {"status": st, "count": len(spans), "trace_match": len(trace_spans), "chat_spans": len(chat_spans),
                              "sample_attrs": (chat_spans[-1].get("attributes") if chat_spans else {})}
    c["otel_spans_traceparent_correlated"] = len(trace_spans) >= 1 and all("duration_ms" in s for s in spans[:3])
    c["otel_genai_attributes"] = bool(chat_spans) and "gen_ai.request.model" in (chat_spans[-1].get("attributes") or {}) and "gen_ai.usage.output_tokens" in (chat_spans[-1].get("attributes") or {})

    # MCP Apps tool call
    st, _, j = call("tools/call", {"name": "holoio_ui_bench", "arguments": {}}, msg_id=140)
    r = (j or {}).get("result") or {}
    sc = r.get("structuredContent") or {}
    ev["details"]["ui_bench_tool"] = {"status": st, "resultType": r.get("resultType"), "cycle_id": sc.get("cycle_id"), "has_resource_link": any(x.get("uri") == "ui://holoio/bench.html" for x in (r.get("content") or []))}
    c["ui_bench_tool_resource_link"] = st == 200 and r.get("resultType") == "complete" and any(x.get("type") == "resource_link" and x.get("uri") == "ui://holoio/bench.html" for x in (r.get("content") or [])) and bool(sc.get("cycle_id"))

    # client library end to end (MRTR sampling + tasks polling + Apps tool)
    try:
        sys.path.insert(0, str(ROOT / "scripts"))
        from holoio_mcp_client import HoloMcpClient
        cl = HoloMcpClient(endpoint=MCP, session=KEY)
        cl.capabilities = {"sampling": {}, "elicitation": {}, "extensions": {"io.modelcontextprotocol/tasks": {}}}
        disc = cl.discover()
        draft_res = cl.call_tool("holoio_draft", {"topic": "HoloIO"}, input_handler=lambda reqs: {"draft": {"role": "assistant", "content": {"type": "text", "text": "Client MRTR OK"}, "model": "holowire-qwen3.5-9b", "stopReason": "endTurn"}} if "draft" in reqs else {})
        job_res = cl.call_tool("holoio_long_job", {"prompt": "Reply with one word: hello", "max_tokens": 16}, task_handler=lambda tid, pi: cl.wait_task(tid))
        job_payload = job_res.get("result") or {}
        ev["details"]["client_e2e"] = {"discover_versions": disc.get("supportedVersions"), "draft": (draft_res.get("structuredContent") or {}).get("draft"),
                                       "task_status": job_res.get("status"), "task_reply": ((job_payload.get("structuredContent") or {}).get("reply") or "")[:40]}
        c["client_library_mrtr_sampling"] = (draft_res.get("structuredContent") or {}).get("draft") == "Client MRTR OK"
        c["client_library_task_polling"] = job_res.get("status") == "completed" and bool((((job_payload.get("structuredContent") or {}).get("reply")) or "").strip())
    except Exception as e:
        ev["details"]["client_e2e"] = {"error": type(e).__name__ + ": " + str(e)[:300]}
        c["client_library_mrtr_sampling"] = False
        c["client_library_task_polling"] = False

    # OpenAPI 3 operation tool
    st, _, j = call("tools/call", {"name": "holoio_openapi_call", "arguments": {"url": BASE + "/holoio/openapi.json", "operation": "GET /holoio/v1/pricing"}}, msg_id=141)
    r = (j or {}).get("result") or {}
    sc = r.get("structuredContent") or {}
    resp = sc.get("response") if isinstance(sc.get("response"), dict) else {}
    ev["details"]["openapi_call_tool"] = {"status": st, "isError": r.get("isError"), "tool_status": sc.get("status"), "operation": sc.get("operation"), "models": len(resp.get("models") or {}), "base_micro_usd": resp.get("base_micro_usd")}
    c["openapi_tool_by_method_path"] = st == 200 and r.get("isError") is False and sc.get("status") == 200 and len(resp.get("models") or {}) >= 30 and int(resp.get("base_micro_usd") or 0) > 0
    st, _, j = call("tools/call", {"name": "holoio_openapi_call", "arguments": {"url": BASE + "/holoio/openapi.json", "operation": "get_holoio_v1_pricing"}}, msg_id=142)
    r2 = (j or {}).get("result") or {}
    sc2 = r2.get("structuredContent") or {}
    c["openapi_tool_by_operation_id"] = st == 200 and r2.get("isError") is False and sc2.get("status") == 200 and sc2.get("operation") == "get_holoio_v1_pricing"
    st, _, j = call("tools/call", {"name": "holoio_openapi_call", "arguments": {"url": "http://127.0.0.1:8080/health", "operation": "GET /health"}}, msg_id=143)
    r3 = (j or {}).get("result") or {}
    ev["details"]["openapi_tool_ssrf"] = {"status": st, "isError": r3.get("isError"), "text": ((r3.get("content") or [{}])[0].get("text") or "")[:120]}
    c["openapi_tool_ssrf_blocked"] = st == 200 and r3.get("isError") is True and "blocked private or local address" in str((r3.get("content") or [{}])[0].get("text") or "")

    # stdio transport
    try:
        env = dict(os.environ, HOLOSOL_SESSION_KEY=KEY)
        p = subprocess.run([sys.executable, str(ROOT / "scripts" / "holoio_mcp_stdio.py")], input="\n".join(json.dumps(x) for x in [
            {"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": {"_meta": meta()}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {"_meta": meta()}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "holoio_models", "arguments": {}, "_meta": meta()}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "holoio_confirm", "arguments": {"action": "stdio check"}, "_meta": meta(caps={"elicitation": {}})}},
        ]) + "\n", capture_output=True, text=True, timeout=60, env=env, cwd=str(ROOT))
        lines = [json.loads(x) for x in p.stdout.splitlines() if x.strip()]
        ev["details"]["stdio"] = {"returncode": p.returncode, "responses": len(lines), "stderr": p.stderr[-200:], "ids": [x.get("id") for x in lines]}
        r0 = (lines[0].get("result") or {}) if len(lines) > 0 else {}
        r1 = (lines[1].get("result") or {}) if len(lines) > 1 else {}
        r2 = ((lines[2].get("result") or {}).get("structuredContent") or {}) if len(lines) > 2 else {}
        r3 = (lines[3].get("result") or {}) if len(lines) > 3 else {}
        c["stdio_discover_and_tools"] = p.returncode == 0 and len(lines) == 4 and r0.get("supportedVersions") == ["2026-07-28"] and len(r1.get("tools") or []) >= 9 and r2.get("count", 0) >= 30
        c["stdio_mrtr_input_required"] = r3.get("resultType") == "input_required" and bool(r3.get("requestState")) and "confirm_action" in (r3.get("inputRequests") or {})
    except Exception as e:
        ev["details"]["stdio"] = {"error": type(e).__name__ + ": " + str(e)[:300]}
        c["stdio_discover_and_tools"] = False
        c["stdio_mrtr_input_required"] = False

    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "mcp_2026_07_28_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all": ev["all_checks_true"], "passed": sum(1 for v in c.values() if v), "total": len(c)}, indent=2))
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
