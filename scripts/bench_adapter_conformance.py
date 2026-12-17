#!/usr/bin/env python3
"""Publish per-adapter conformance rows into the live HoloIO bench.

For each protocol adapter row:
  - reads its conformance evidence JSON (passed/items checks)
  - runs one live probe against https://rpc.holosol.xyz to measure time to done
    and actual credits charged (via X-Holo-Credits-Charged / protocol fields)
  - builds a bench row with pass/fail, time p50/p95, cost USD, tokens in/out,
    harness name + commit, label holoio_only
  - pushes rows + index entries to lt-1 where bench_state.save_cycle updates
    /mnt/holosol/bench/current.json
Then verifies the live /holoio/v1/bench endpoint lists every adapter row.
"""
from __future__ import annotations

import base64
import hashlib
import json
import pathlib
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
KEY = pathlib.Path("/tmp/recovered_key.txt").read_text().strip()
BASE = "https://rpc.holosol.xyz"
MODEL = "holowire-qwen3.5-9b"
AUTH = {"Authorization": "Bearer " + KEY}
CREDIT_USD = 0.00005  # 1 credit = 50 micro-USD


def raw(method: str, path: str, body=None, headers=None, raw_body: bytes | None = None, content_type: str | None = None):
    h = {"User-Agent": "holoio-bench-adapter-conformance/1", "Accept": "application/json, text/event-stream, text/plain, application/x-ndjson"}
    if headers:
        h.update(headers)
    if raw_body is not None:
        data = raw_body
        if content_type:
            h.setdefault("Content-Type", content_type)
    elif body is not None:
        data = json.dumps(body).encode()
        h.setdefault("Content-Type", "application/json")
    else:
        data = None
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=150) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()


def http_probe(path: str, body=None, headers=None, raw_body=None, content_type=None, parse_usage=None):
    t0 = time.time()
    st, h, rawb = raw("POST", path, body=body, headers=headers or AUTH, raw_body=raw_body, content_type=content_type)
    ms = round((time.time() - t0) * 1000, 2)
    credits = int(h.get("x-holo-credits-charged") or 0)
    quote = int(h.get("x-holoio-price-micro-usd") or 0)
    usage = {"prompt_tokens": 0, "completion_tokens": 0}
    if parse_usage and st == 200:
        try:
            usage = parse_usage(rawb) or usage
        except Exception:
            pass
    return {"status": st, "ms": ms, "credits": credits, "quote_micro_usd": quote, "tokens_in": int(usage.get("prompt_tokens") or 0), "tokens_out": int(usage.get("completion_tokens") or 0), "ok": st == 200}


def usage_openai(rawb):
    u = (json.loads(rawb).get("usage") or {})
    return {"prompt_tokens": u.get("prompt_tokens") or u.get("input_tokens") or 0, "completion_tokens": u.get("completion_tokens") or u.get("output_tokens") or 0}


def usage_anthropic(rawb):
    u = (json.loads(rawb).get("usage") or {})
    return {"prompt_tokens": u.get("input_tokens") or 0, "completion_tokens": u.get("output_tokens") or 0}


def usage_gemini(rawb):
    u = (json.loads(rawb).get("usageMetadata") or {})
    return {"prompt_tokens": u.get("promptTokenCount") or 0, "completion_tokens": u.get("candidatesTokenCount") or 0}


def usage_cohere(rawb):
    b = ((json.loads(rawb).get("usage") or {}).get("billed_units") or {})
    return {"prompt_tokens": b.get("input_tokens") or 0, "completion_tokens": b.get("output_tokens") or 0}


def probe_websocket():
    import websocket
    url = "wss://rpc.holosol.xyz/holoio/ws"
    t0 = time.time()
    ws = websocket.create_connection(url, header=["Authorization: Bearer " + KEY, "User-Agent: holoio-bench-probe/1"], timeout=120)
    ws.send(json.dumps({"model": MODEL, "messages": [{"role": "user", "content": "Reply ok"}], "max_tokens": 8}))
    done = None
    while True:
        m = json.loads(ws.recv())
        if m.get("type") == "done":
            done = m
            break
        if m.get("type") == "error":
            break
    ms = round((time.time() - t0) * 1000, 2)
    ws.close()
    return {"status": 200 if done else 500, "ms": ms, "credits": int((done or {}).get("credits_charged") or 0), "quote_micro_usd": int((done or {}).get("quote_micro_usd") or 0),
            "tokens_in": int(((done or {}).get("usage") or {}).get("prompt_tokens") or 0), "tokens_out": int(((done or {}).get("usage") or {}).get("completion_tokens") or 0), "ok": bool(done)}


def probe_vercel():
    t0 = time.time()
    st, h, rawb = raw("POST", "/holoio/v1/stream", {"model": MODEL, "messages": [{"role": "user", "parts": [{"type": "text", "text": "Reply ok"}]}], "max_tokens": 8}, AUTH)
    ms = round((time.time() - t0) * 1000, 2)
    usage = {}
    for ln in rawb.decode("utf-8", "replace").splitlines():
        if ln.startswith("data: ") and '"data-holoio-usage"' in ln:
            try:
                usage = (json.loads(ln[6:]).get("data") or {})
            except Exception:
                pass
    return {"status": st, "ms": ms, "credits": int(usage.get("creditsCharged") or 0), "quote_micro_usd": int(usage.get("quoteMicroUsd") or 0),
            "tokens_in": int(usage.get("promptTokens") or 0), "tokens_out": int(usage.get("completionTokens") or 0), "ok": st == 200}


def probe_grpc():
    import grpc
    sys.path.insert(0, str(ROOT / "scripts"))
    import holoio_pb2
    import holoio_pb2_grpc
    t0 = time.time()
    ch = grpc.secure_channel("rpc.holosol.xyz:443", grpc.ssl_channel_credentials())
    stub = holoio_pb2_grpc.HoloIOStub(ch)
    r = stub.Chat(holoio_pb2.ChatRequest(model=MODEL, prompt="Reply ok", max_tokens=8), metadata=(("authorization", "Bearer " + KEY),), timeout=120)
    ms = round((time.time() - t0) * 1000, 2)
    ch.close()
    return {"status": 200, "ms": ms, "credits": int(r.credits_charged or 0), "quote_micro_usd": int(r.quote_micro_usd or 0),
            "tokens_in": int(r.usage.prompt_tokens or 0), "tokens_out": int(r.usage.completion_tokens or 0), "ok": bool(r.content.strip())}


def probe_mcp():
    body = {"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": {"_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientCapabilities": {}}}}
    h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "server/discover"}
    t0 = time.time()
    st, hdrs, rawb = raw("POST", "/holoio/mcp", body, h)
    ms = round((time.time() - t0) * 1000, 2)
    return {"status": st, "ms": ms, "credits": 0, "quote_micro_usd": 0, "tokens_in": 0, "tokens_out": 0, "ok": st == 200}


def probe_a2a():
    t0 = time.time()
    st, h, rawb = raw("POST", "/holoio/a2a", {"jsonrpc": "2.0", "id": "probe-1", "method": "message/send", "params": {"message": {"role": "user", "parts": [{"kind": "text", "text": "Reply ok"}], "messageId": "m1", "contextId": "bench"}, "metadata": {"model": MODEL, "maxTokens": 8}}}, AUTH)
    ms = round((time.time() - t0) * 1000, 2)
    try:
        md = ((json.loads(rawb).get("result") or {}).get("metadata") or {})
    except Exception:
        md = {}
    return {"status": st, "ms": ms, "credits": int(md.get("creditsCharged") or 0), "quote_micro_usd": int(md.get("quoteMicroUsd") or 0), "tokens_in": 0, "tokens_out": 0, "ok": st == 200}


def main() -> int:
    head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=str(ROOT), capture_output=True, text=True).stdout.strip()
    rows_spec = [
        ("adapter_openai_chat", "results/openai_adapter_conformance.json", "OpenAI Chat Completions /v1/chat/completions JSON+SSE, /v1/completions, /v1/models, hr1 receipt, official openai SDK",
         lambda: http_probe("/v1/chat/completions", {"model": MODEL, "messages": [{"role": "user", "content": "Reply ok"}], "max_tokens": 8}, parse_usage=usage_openai)),
        ("adapter_anthropic_messages", "results/anthropic_adapter_conformance.json", "Anthropic Messages /v1/messages JSON+full SSE, count_tokens, batches, official anthropic SDK",
         lambda: http_probe("/v1/messages", {"model": MODEL, "max_tokens": 8, "messages": [{"role": "user", "content": "Reply ok"}]}, headers={"x-api-key": KEY, "anthropic-version": "2023-06-01"}, parse_usage=usage_anthropic)),
        ("adapter_openai_responses", "results/responses_adapter_conformance.json", "OpenAI Responses /v1/responses typed SSE events, tools/reasoning/background, official openai SDK",
         lambda: http_probe("/v1/responses", {"model": MODEL, "input": "Reply ok", "max_output_tokens": 8}, parse_usage=usage_openai)),
        ("adapter_gemini_ollama_llamacpp", "results/gemini_ollama_adapter_conformance.json", "Gemini generateContent/stream/countTokens, Ollama chat/generate/tags NDJSON, llama.cpp native completion, official SDKs",
         lambda: http_probe("/v1beta/models/" + MODEL + ":generateContent?key=" + KEY, {"contents": [{"role": "user", "parts": [{"text": "Reply ok"}]}], "generationConfig": {"maxOutputTokens": 8}}, headers={}, parse_usage=usage_gemini)),
        ("adapter_function_calling", "results/function_calling_conformance.json", "Function calling OpenAI/Anthropic/Gemini shapes: tools, tool_choice, parallel calls, streaming, tool result round trip, SDKs",
         lambda: http_probe("/v1/chat/completions", {"model": MODEL, "messages": [{"role": "user", "content": "What time is it in Paris? Use get_time."}], "max_tokens": 120, "tools": [{"type": "function", "function": {"name": "get_time", "description": "Get local time", "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}}], "tool_choice": {"type": "function", "function": {"name": "get_time"}}}, parse_usage=usage_openai)),
        ("adapter_embeddings_rerank", "results/embeddings_rerank_conformance.json", "Embeddings OpenAI/Gemini/Cohere/Ollama and rerank Cohere/Jina with hr1 receipts and official SDKs",
         lambda: http_probe("/v1/embeddings", {"model": "holoio-embed-hash-256", "input": ["bench adapter probe", "second text"], "dimensions": 32}, parse_usage=lambda rawb: {"prompt_tokens": (json.loads(rawb).get("usage") or {}).get("total_tokens") or 0, "completion_tokens": 0})),
        ("adapter_files_batches_provider_shapes", "results/provider_shapes_conformance.json", "Cohere chat, provider aliases, Azure, Gemini Live, files+batches, Bedrock Converse/Stream, Vertex",
         lambda: http_probe("/v2/chat", {"model": MODEL, "messages": [{"role": "user", "content": "Reply ok"}], "max_tokens": 8}, parse_usage=usage_cohere)),
        ("adapter_mcp_2026_07_28", "results/mcp_2026_07_28_conformance.json", "MCP 2026-07-28 stateless HTTP+stdio: discover, MRTR, tasks, Apps, OTel, OpenAPI tool, hr1",
         probe_mcp),
        ("adapter_websocket", "results/websocket_conformance.json", "WebSocket wss://rpc.holosol.xyz/holoio/ws start/delta/done frames, ping/pong, transcript hr1 receipt",
         probe_websocket),
        ("adapter_vercel_stream", "results/vercel_ai_stream_conformance.json", "Vercel AI SDK data stream (UI Message Stream v1 + legacy) with usage and hr1 receipt",
         probe_vercel),
        ("adapter_grpc", "results/grpc_conformance.json", "gRPC holoio.v1.HoloIO Chat/ChatStream/Embed over HTTP/2 TLS with canonical payload and trailing metadata receipts",
         probe_grpc),
        ("adapter_a2a", "results/a2a_conformance.json", "A2A agent card, message/send task, message/stream SSE updates, tasks/get, tasks/cancel, hr1 receipts",
         probe_a2a),
        ("adapter_ag_ui_acp", "results/agui_acp_conformance.json", "AG-UI SSE events and Agent Client Protocol HTTP NDJSON session/update streams",
         lambda: http_probe("/holoio/ag-ui", {"threadId": "bench", "runId": "probe", "messages": [{"id": "m1", "role": "user", "content": "Reply ok"}], "forwardedProps": {"model": MODEL, "maxTokens": 8}})),
        ("adapter_moderation_input", "results/input_moderation_conformance.json", "OpenAI moderation endpoint and generic input encodings (JSON, multipart, base64/data URL, remote URL SSRF-guarded, raw bytes)",
         lambda: http_probe("/v1/moderations", {"input": "Hello, how are you today?"})),
    ]
    rows = []
    index_entries = []
    details = {}
    for suite, res_file, desc, probe_fn in rows_spec:
        res_path = ROOT / res_file
        ev = json.loads(res_path.read_text())
        checks = ev.get("checks") or {}
        items = len(checks) if checks else 1
        passed = sum(1 for v in checks.values() if v) if checks else (1 if ev.get("all_checks_true") else 0)
        probe = probe_fn()
        if not probe.get("ok") or probe.get("status") != 200:
            raise SystemExit(f"probe failed for {suite}: {probe}")
        cost_usd = round(probe["credits"] * CREDIT_USD, 8)
        row = {
            "suite": suite, "category": "HoloIO protocol families", "description": desc,
            "passed": passed, "items": items, "tokens_in": probe.get("tokens_in", 0), "tokens_out": probe.get("tokens_out", 0),
            "time_p50_ms": probe["ms"], "time_p95_ms": probe["ms"],
            "time_basis": "end-to-end wall-clock at caller to https://rpc.holosol.xyz for one live adapter probe",
            "harness": "HoloIO adapter conformance (official SDK + wire protocol)", "harness_commit": head, "shots": 0,
            "usd_per_item": round(cost_usd / items, 10) if items else None, "row_cost_usd": cost_usd,
            "other_side": "unmatched", "partial": False, "overlap_13gram": None, "replay_mismatches": 0,
            "harness_pending": False, "label": "holoio_only", "evidence_file": res_file,
            "probe": {"credits_charged": probe["credits"], "quote_micro_usd": probe["quote_micro_usd"], "time_ms": probe["ms"]},
        }
        rows.append(row)
        index_entries.append({"suite": suite, "category": "HoloIO protocol families", "description": desc, "harness": row["harness"],
                              "harness_installed": True, "harness_pending": False, "expected_items": items, "shots": 0,
                              "other_side": "unmatched", "harness_commit": head})
        details[suite] = {"passed": passed, "items": items, "time_ms": probe["ms"], "credits_charged": probe["credits"], "row_cost_usd": cost_usd}

    payload = json.dumps({"rows": rows, "index_entries": index_entries})
    remote_script = ROOT / "scripts" / "bench_publish_adapter_rows_remote.py"
    p = subprocess.run(["ssh", "-o", "ConnectTimeout=10", "root@84.32.151.122", "python3 /tmp/bench_publish_adapter_rows_remote.py"], input=payload, capture_output=True, text=True, timeout=60)
    if p.returncode != 0:
        raise SystemExit("remote publish failed: " + p.stderr[-500:])
    pub = json.loads(p.stdout.strip().splitlines()[-1])

    # verify live bench endpoint lists every adapter row with pass/fail, time and cost
    st, h, rawb = raw("GET", "/holoio/v1/bench")
    bench = json.loads(rawb) if st == 200 else {}
    live_rows = bench.get("rows") or {}
    missing = [r["suite"] for r in rows if r["suite"] not in live_rows]
    bad = []
    for r in rows:
        lr = live_rows.get(r["suite"]) or {}
        if not (lr.get("passed") == r["passed"] and lr.get("items") == r["items"] and lr.get("time_p50_ms") is not None and lr.get("row_cost_usd") is not None and lr.get("label") == "holoio_only"):
            bad.append({"suite": r["suite"], "live": {k: lr.get(k) for k in ("passed", "items", "time_p50_ms", "row_cost_usd", "label")}})
    ev = {"schema": "holoio/bench-adapter-conformance/1", "generated_unix": int(time.time()), "harness_commit": head,
          "checks": {"remote_publish_ok": True, "all_rows_live": not missing, "all_rows_have_scores_time_cost": not bad},
          "publish_result": pub, "rows": details, "live_bench_cycle": bench.get("cycle_id"), "live_bench_counts": bench.get("counts"),
          "live_rows_checked": len(rows), "missing": missing, "bad": bad}
    ev["all_checks_true"] = all(ev["checks"].values())
    (ROOT / "results" / "bench_adapter_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": ev["checks"], "all": ev["all_checks_true"], "rows": len(rows), "live_bench_counts": bench.get("counts"), "publish": pub}, indent=2))
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
