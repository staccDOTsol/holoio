#!/usr/bin/env python3
"""Function calling conformance across OpenAI, Anthropic and Gemini adapter shapes.

Live against https://rpc.holosol.xyz: tools/tool_calls, tool_use/tool_result,
functionDeclarations/functionCall/functionResponse, parallel calls, tool_choice /
toolConfig modes, tool result round trips, typed streaming, Ed25519 hr1 receipts
over exact response bytes, and official SDK round trips (openai, anthropic,
google-genai).
"""
from __future__ import annotations

import base64
import hashlib
import json
import pathlib
import time
import urllib.error
import urllib.parse
import urllib.request

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

ROOT = pathlib.Path(__file__).resolve().parents[1]
KEY = pathlib.Path("/tmp/recovered_key.txt").read_text().strip()
BASE = "https://rpc.holosol.xyz"
MODEL = "holowire-qwen3.5-9b"
PUB = Ed25519PublicKey.from_public_bytes(bytes.fromhex(json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())["public_key_hex"]))

WEATHER_PARAMS = {"type": "object", "properties": {"city": {"type": "string", "description": "City name"}}, "required": ["city"]}
TIME_PARAMS = {"type": "object", "properties": {"city": {"type": "string", "description": "City name"}}, "required": ["city"]}


def raw(method: str, path: str, body=None, headers=None):
    h = {"User-Agent": "holoio-tools-conformance/1", "Accept": "application/json"}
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
    ev = {"schema": "holoio/function-calling-conformance/1", "generated_unix": int(time.time()), "checks": {}, "details": {}}
    c = ev["checks"]
    auth = {"Authorization": "Bearer " + KEY}

    # ---------------- OpenAI shape ----------------
    oa_tools = [
        {"type": "function", "function": {"name": "get_weather", "description": "Get current weather for a city", "parameters": WEATHER_PARAMS}},
        {"type": "function", "function": {"name": "get_time", "description": "Get local time for a city", "parameters": TIME_PARAMS}},
    ]
    st, h, rawb = raw("POST", "/v1/chat/completions", {"model": MODEL, "messages": [{"role": "user", "content": "What is the weather in Paris? Use get_weather."}],
                                                        "tools": oa_tools, "tool_choice": "auto", "max_tokens": 160}, auth)
    j = json.loads(rawb)
    msg = ((j.get("choices") or [{}])[0].get("message") or {})
    tcs = msg.get("tool_calls") or []
    args0 = json.loads(tcs[0]["function"]["arguments"]) if tcs else {}
    ev["details"]["openai_single"] = {"status": st, "finish_reason": (j.get("choices") or [{}])[0].get("finish_reason"), "tool_calls": tcs, "receipt": verify(h.get("x-holo-receipt"), rawb)}
    c["openai_tool_call"] = st == 200 and len(tcs) == 1 and tcs[0]["function"]["name"] == "get_weather" and "paris" in str(args0.get("city", "")).lower() and (j.get("choices") or [{}])[0].get("finish_reason") == "tool_calls"
    c["openai_tool_call_receipt"] = verify(h.get("x-holo-receipt"), rawb)

    st, h, rawb = raw("POST", "/v1/chat/completions", {"model": MODEL, "messages": [{"role": "user", "content": "Get the weather in Paris and the weather in Tokyo in parallel using get_weather for both, and tell me the time in Paris using get_time."}],
                                                        "tools": oa_tools, "tool_choice": "auto", "max_tokens": 220}, auth)
    j = json.loads(rawb)
    tcs = (((j.get("choices") or [{}])[0].get("message") or {}).get("tool_calls")) or []
    names = [t["function"]["name"] for t in tcs]
    ev["details"]["openai_parallel"] = {"status": st, "count": len(tcs), "names": names}
    c["openai_parallel_calls"] = st == 200 and len(tcs) >= 2 and names.count("get_weather") >= 1

    st, h, rawb = raw("POST", "/v1/chat/completions", {"model": MODEL, "messages": [{"role": "user", "content": "What is the weather in Paris? Use get_weather."}],
                                                        "tools": oa_tools, "tool_choice": {"type": "function", "function": {"name": "get_time"}}, "max_tokens": 160}, auth)
    j = json.loads(rawb)
    tcs = (((j.get("choices") or [{}])[0].get("message") or {}).get("tool_calls")) or []
    ev["details"]["openai_forced"] = {"status": st, "names": [t["function"]["name"] for t in tcs]}
    c["openai_tool_choice_forced"] = st == 200 and len(tcs) == 1 and tcs[0]["function"]["name"] == "get_time"

    # tool result round trip
    call_id = "call_conf_1"
    st, h, rawb = raw("POST", "/v1/chat/completions", {"model": MODEL, "messages": [
        {"role": "user", "content": "What is the weather in Paris?"},
        {"role": "assistant", "content": None, "tool_calls": [{"id": call_id, "type": "function", "function": {"name": "get_weather", "arguments": "{\"city\":\"Paris\"}"}}]},
        {"role": "tool", "tool_call_id": call_id, "content": "Sunny, 22 C in Paris with light wind"},
    ], "tools": oa_tools, "max_tokens": 120}, auth)
    j = json.loads(rawb)
    ch0 = (j.get("choices") or [{}])[0]
    final_text = ((ch0.get("message") or {}).get("content")) or ""
    ev["details"]["openai_tool_result"] = {"status": st, "finish_reason": ch0.get("finish_reason"), "text": final_text[:160]}
    c["openai_tool_result_roundtrip"] = st == 200 and ch0.get("finish_reason") == "stop" and ("22" in final_text or "sunny" in final_text.lower()) and not (ch0.get("message") or {}).get("tool_calls")

    # OpenAI streaming with tools
    st, h, rawb = raw("POST", "/v1/chat/completions", {"model": MODEL, "messages": [{"role": "user", "content": "What is the weather in Paris? Use get_weather."}],
                                                        "tools": oa_tools, "tool_choice": "auto", "max_tokens": 160, "stream": True}, auth)
    txt = rawb.decode("utf-8", "replace")
    chunks = []
    for ln in txt.splitlines():
        if ln.startswith("data: ") and ln[6:].strip() != "[DONE]":
            try:
                chunks.append(json.loads(ln[6:]))
            except Exception:
                pass
    deltas = [d for ch in chunks for d in ((ch.get("choices") or [{}])[0].get("delta") or {}).get("tool_calls", [])]
    finishes = [(ch.get("choices") or [{}])[0].get("finish_reason") for ch in chunks]
    ev["details"]["openai_stream_tools"] = {"status": st, "chunks": len(chunks), "delta_calls": len(deltas), "finishes": finishes, "has_done": "[DONE]" in txt}
    c["openai_stream_tool_calls"] = st == 200 and len(deltas) >= 2 and any(d.get("function", {}).get("name") == "get_weather" for d in deltas) and "tool_calls" in finishes and "[DONE]" in txt
    c["openai_stream_tools_receipt"] = verify(h.get("x-holo-receipt"), rawb)

    # OpenAI official SDK round trip
    try:
        import openai
        client = openai.OpenAI(api_key=KEY, base_url=BASE + "/v1", timeout=150)
        r = client.chat.completions.create(model=MODEL, messages=[{"role": "user", "content": "What is the weather in Paris? Use get_weather."}], tools=oa_tools, tool_choice="auto", max_tokens=160)
        m = r.choices[0].message
        sdk_tcs = m.tool_calls or []
        sdk_call = sdk_tcs[0] if sdk_tcs else None
        sdk_args = json.loads(sdk_call.function.arguments) if sdk_call else {}
        r2 = client.chat.completions.create(model=MODEL, messages=[
            {"role": "user", "content": "What is the weather in Paris?"},
            {"role": "assistant", "content": None, "tool_calls": [{"id": sdk_call.id, "type": "function", "function": {"name": sdk_call.function.name, "arguments": sdk_call.function.arguments}}]},
            {"role": "tool", "tool_call_id": sdk_call.id, "content": "Sunny, 22 C in Paris"},
        ], tools=oa_tools, max_tokens=120)
        sdk_final = r2.choices[0].message.content or ""
        ev["details"]["openai_sdk"] = {"call": sdk_call.function.name if sdk_call else None, "args": sdk_args, "final": sdk_final[:120]}
        c["openai_sdk_roundtrip"] = bool(sdk_call) and sdk_call.function.name == "get_weather" and "22" in sdk_final
    except Exception as e:
        ev["details"]["openai_sdk"] = {"error": type(e).__name__ + ": " + str(e)[:300]}
        c["openai_sdk_roundtrip"] = False

    # ---------------- Anthropic shape ----------------
    an_tools = [
        {"name": "get_weather", "description": "Get current weather for a city", "input_schema": WEATHER_PARAMS},
        {"name": "get_time", "description": "Get local time for a city", "input_schema": TIME_PARAMS},
    ]
    an_headers = {"x-api-key": KEY, "anthropic-version": "2023-06-01"}
    st, h, rawb = raw("POST", "/v1/messages", {"model": MODEL, "max_tokens": 160, "tools": an_tools,
                                               "messages": [{"role": "user", "content": "What is the weather in Paris? Use get_weather."}]}, an_headers)
    j = json.loads(rawb)
    blocks = j.get("content") or []
    tu = [b for b in blocks if b.get("type") == "tool_use"]
    ev["details"]["anthropic_single"] = {"status": st, "stop_reason": j.get("stop_reason"), "blocks": blocks}
    c["anthropic_tool_use"] = st == 200 and j.get("stop_reason") == "tool_use" and len(tu) == 1 and tu[0].get("name") == "get_weather" and "paris" in str((tu[0].get("input") or {}).get("city", "")).lower()
    c["anthropic_tool_use_receipt"] = verify(h.get("x-holo-receipt"), rawb)

    st, h, rawb = raw("POST", "/v1/messages", {"model": MODEL, "max_tokens": 220, "tools": an_tools,
                                               "messages": [{"role": "user", "content": "Get the weather in Paris and the weather in Tokyo in parallel using get_weather for both, and tell me the time in Paris using get_time."}]}, an_headers)
    j = json.loads(rawb)
    tu = [b for b in (j.get("content") or []) if b.get("type") == "tool_use"]
    ev["details"]["anthropic_parallel"] = {"status": st, "count": len(tu), "names": [b.get("name") for b in tu]}
    c["anthropic_parallel_calls"] = st == 200 and len(tu) >= 2 and [b.get("name") for b in tu].count("get_weather") >= 1

    st, h, rawb = raw("POST", "/v1/messages", {"model": MODEL, "max_tokens": 160, "tools": an_tools, "tool_choice": {"type": "tool", "name": "get_time"},
                                               "messages": [{"role": "user", "content": "What is the weather in Paris? Use get_weather."}]}, an_headers)
    j = json.loads(rawb)
    tu = [b for b in (j.get("content") or []) if b.get("type") == "tool_use"]
    ev["details"]["anthropic_forced"] = {"status": st, "names": [b.get("name") for b in tu]}
    c["anthropic_tool_choice_forced"] = st == 200 and len(tu) == 1 and tu[0].get("name") == "get_time"

    tool_use_id = "toolu_conf_1"
    st, h, rawb = raw("POST", "/v1/messages", {"model": MODEL, "max_tokens": 120, "tools": an_tools, "messages": [
        {"role": "user", "content": "What is the weather in Paris?"},
        {"role": "assistant", "content": [{"type": "tool_use", "id": tool_use_id, "name": "get_weather", "input": {"city": "Paris"}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tool_use_id, "content": "Sunny, 22 C in Paris with light wind"}]},
    ]}, an_headers)
    j = json.loads(rawb)
    text_blocks = [b.get("text", "") for b in (j.get("content") or []) if b.get("type") == "text"]
    final_text = " ".join(text_blocks)
    ev["details"]["anthropic_tool_result"] = {"status": st, "stop_reason": j.get("stop_reason"), "text": final_text[:160]}
    c["anthropic_tool_result_roundtrip"] = st == 200 and j.get("stop_reason") == "end_turn" and ("22" in final_text or "sunny" in final_text.lower())

    st, h, rawb = raw("POST", "/v1/messages", {"model": MODEL, "max_tokens": 160, "tools": an_tools, "stream": True,
                                               "messages": [{"role": "user", "content": "What is the weather in Paris? Use get_weather."}]}, dict(an_headers, Accept="text/event-stream"))
    txt = rawb.decode("utf-8", "replace")
    events = [(ln.split("event: ", 1)[1].strip(), json.loads(nxt[6:])) for ln, nxt in zip(txt.splitlines(), txt.splitlines()[1:]) if ln.startswith("event: ") and nxt.startswith("data: ")]
    starts = [d for n, d in events if n == "content_block_start" and (d.get("content_block") or {}).get("type") == "tool_use"]
    deltas = [d for n, d in events if n == "content_block_delta" and (d.get("delta") or {}).get("type") == "input_json_delta"]
    md = [d for n, d in events if n == "message_delta"]
    ev["details"]["anthropic_stream_tools"] = {"status": st, "events": [n for n, _ in events], "starts": len(starts), "deltas": len(deltas), "stop_reason": (md[-1].get("delta") or {}).get("stop_reason") if md else None, "receipt": verify(h.get("x-holo-receipt"), rawb)}
    c["anthropic_stream_tool_use"] = st == 200 and len(starts) == 1 and starts[0]["content_block"].get("name") == "get_weather" and len(deltas) >= 1 and md and (md[-1].get("delta") or {}).get("stop_reason") == "tool_use"
    c["anthropic_stream_tools_receipt"] = verify(h.get("x-holo-receipt"), rawb)

    try:
        import anthropic
        acl = anthropic.Anthropic(base_url=BASE, api_key=KEY, timeout=150)
        r = acl.messages.create(model=MODEL, max_tokens=160, tools=an_tools, messages=[{"role": "user", "content": "What is the weather in Paris? Use get_weather."}])
        tus = [b for b in r.content if getattr(b, "type", None) == "tool_use"]
        tu0 = tus[0] if tus else None
        r2 = acl.messages.create(model=MODEL, max_tokens=120, tools=an_tools, messages=[
            {"role": "user", "content": "What is the weather in Paris?"},
            {"role": "assistant", "content": [{"type": "tool_use", "id": tu0.id, "name": tu0.name, "input": tu0.input}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tu0.id, "content": "Sunny, 22 C in Paris"}]},
        ])
        sdk_text = " ".join(getattr(b, "text", "") for b in r2.content)
        ev["details"]["anthropic_sdk"] = {"stop_reason": r.stop_reason, "name": getattr(tu0, "name", None), "input": getattr(tu0, "input", None), "final": sdk_text[:120]}
        c["anthropic_sdk_roundtrip"] = r.stop_reason == "tool_use" and tu0 is not None and tu0.name == "get_weather" and "22" in sdk_text
    except Exception as e:
        ev["details"]["anthropic_sdk"] = {"error": type(e).__name__ + ": " + str(e)[:300]}
        c["anthropic_sdk_roundtrip"] = False

    # ---------------- Gemini shape ----------------
    gem_tools = [{"functionDeclarations": [
        {"name": "get_weather", "description": "Get current weather for a city", "parameters": WEATHER_PARAMS},
        {"name": "get_time", "description": "Get local time for a city", "parameters": TIME_PARAMS},
    ]}]
    qkey = "?key=" + urllib.parse.quote(KEY)
    st, h, rawb = raw("POST", "/v1beta/models/" + MODEL + ":generateContent" + qkey, {"contents": [{"role": "user", "parts": [{"text": "What is the weather in Paris? Use get_weather."}]}],
                                                                                   "tools": gem_tools, "generationConfig": {"maxOutputTokens": 160}})
    j = json.loads(rawb)
    parts = (((j.get("candidates") or [{}])[0].get("content") or {}).get("parts")) or []
    fcs = [p["functionCall"] for p in parts if isinstance(p, dict) and isinstance(p.get("functionCall"), dict)]
    ev["details"]["gemini_single"] = {"status": st, "parts": parts, "receipt": verify(h.get("x-holo-receipt"), rawb)}
    c["gemini_function_call"] = st == 200 and len(fcs) == 1 and fcs[0].get("name") == "get_weather" and "paris" in str((fcs[0].get("args") or {}).get("city", "")).lower()
    c["gemini_function_call_receipt"] = verify(h.get("x-holo-receipt"), rawb)

    st, h, rawb = raw("POST", "/v1beta/models/" + MODEL + ":generateContent" + qkey, {"contents": [{"role": "user", "parts": [{"text": "Get the weather in Paris and the weather in Tokyo in parallel using get_weather for both, and tell me the time in Paris using get_time."}]}],
                                                                                   "tools": gem_tools, "generationConfig": {"maxOutputTokens": 220}})
    j = json.loads(rawb)
    parts = (((j.get("candidates") or [{}])[0].get("content") or {}).get("parts")) or []
    fcs = [p["functionCall"] for p in parts if isinstance(p, dict) and isinstance(p.get("functionCall"), dict)]
    ev["details"]["gemini_parallel"] = {"status": st, "count": len(fcs), "names": [f.get("name") for f in fcs]}
    c["gemini_parallel_calls"] = st == 200 and len(fcs) >= 2 and [f.get("name") for f in fcs].count("get_weather") >= 1

    st, h, rawb = raw("POST", "/v1beta/models/" + MODEL + ":generateContent" + qkey, {"contents": [{"role": "user", "parts": [{"text": "What is the weather in Paris? Use get_weather."}]}],
                                                                                   "tools": gem_tools, "toolConfig": {"functionCallingConfig": {"mode": "ANY", "allowedFunctionNames": ["get_time"]}}, "generationConfig": {"maxOutputTokens": 160}})
    j = json.loads(rawb)
    parts = (((j.get("candidates") or [{}])[0].get("content") or {}).get("parts")) or []
    fcs = [p["functionCall"] for p in parts if isinstance(p, dict) and isinstance(p.get("functionCall"), dict)]
    ev["details"]["gemini_forced"] = {"status": st, "names": [f.get("name") for f in fcs]}
    c["gemini_toolconfig_forced"] = st == 200 and len(fcs) == 1 and fcs[0].get("name") == "get_time"

    st, h, rawb = raw("POST", "/v1beta/models/" + MODEL + ":generateContent" + qkey, {"contents": [
        {"role": "user", "parts": [{"text": "What is the weather in Paris?"}]},
        {"role": "model", "parts": [{"functionCall": {"name": "get_weather", "args": {"city": "Paris"}}}]},
        {"role": "user", "parts": [{"functionResponse": {"name": "get_weather", "response": {"weather": "Sunny, 22 C in Paris"}}}]},
    ], "tools": gem_tools, "generationConfig": {"maxOutputTokens": 120}})
    j = json.loads(rawb)
    parts = (((j.get("candidates") or [{}])[0].get("content") or {}).get("parts")) or []
    final_text = " ".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
    ev["details"]["gemini_tool_result"] = {"status": st, "text": final_text[:160], "parts": parts}
    c["gemini_function_response_roundtrip"] = st == 200 and ("22" in final_text or "sunny" in final_text.lower())

    st, h, rawb = raw("POST", "/v1beta/models/" + MODEL + ":streamGenerateContent?alt=sse&key=" + urllib.parse.quote(KEY), {"contents": [{"role": "user", "parts": [{"text": "What is the weather in Paris? Use get_weather."}]}],
                                                                                              "tools": gem_tools, "generationConfig": {"maxOutputTokens": 160}})
    txt = rawb.decode("utf-8", "replace")
    chunks = []
    for ln in txt.splitlines():
        if ln.startswith("data: "):
            try:
                chunks.append(json.loads(ln[6:]))
            except Exception:
                pass
    fcs = []
    for ch in chunks:
        for cand in ch.get("candidates") or []:
            for p in (cand.get("content") or {}).get("parts") or []:
                if isinstance(p, dict) and isinstance(p.get("functionCall"), dict):
                    fcs.append(p["functionCall"])
    ev["details"]["gemini_stream_tools"] = {"status": st, "chunks": len(chunks), "calls": fcs, "receipt": verify(h.get("x-holo-receipt"), rawb)}
    c["gemini_stream_function_call"] = st == 200 and "text/event-stream" in (h.get("content-type") or "") and len(chunks) >= 2 and len(fcs) == 1 and fcs[0].get("name") == "get_weather"
    c["gemini_stream_tools_receipt"] = verify(h.get("x-holo-receipt"), rawb)

    try:
        from google import genai
        from google.genai import types
        gclient = genai.Client(api_key=KEY, http_options=types.HttpOptions(base_url=BASE, api_version="v1beta"))
        gtools = [types.Tool(function_declarations=[
            types.FunctionDeclaration(name="get_weather", description="Get current weather for a city", parameters=types.Schema(type="OBJECT", properties={"city": types.Schema(type="STRING")}, required=["city"])),
            types.FunctionDeclaration(name="get_time", description="Get local time for a city", parameters=types.Schema(type="OBJECT", properties={"city": types.Schema(type="STRING")}, required=["city"])),
        ])]
        gr = gclient.models.generate_content(model=MODEL, contents="What is the weather in Paris? Use get_weather.", config=types.GenerateContentConfig(tools=gtools, max_output_tokens=160))
        gfc = (gr.function_calls or [None])[0]
        ev["details"]["gemini_sdk"] = {"function_calls": [(f.name, f.args) for f in (gr.function_calls or [])]}
        c["gemini_sdk_roundtrip"] = gfc is not None and gfc.name == "get_weather" and "paris" in str((gfc.args or {}).get("city", "")).lower()
    except Exception as e:
        ev["details"]["gemini_sdk"] = {"error": type(e).__name__ + ": " + str(e)[:300]}
        c["gemini_sdk_roundtrip"] = False

    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "function_calling_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all": ev["all_checks_true"], "passed": sum(1 for v in c.values() if v), "total": len(c)}, indent=2))
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
