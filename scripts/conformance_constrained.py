#!/usr/bin/env python3
"""Conformance for HoloIO-1 ONNX grammar-constrained and JSON-schema-constrained greedy decoding."""
from __future__ import annotations

import base64
import hashlib
import json
import pathlib
import re
import sys
import time
import urllib.error
import urllib.request

import jsonschema
import numpy as np
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

ROOT = pathlib.Path(__file__).resolve().parents[1]
BASE = "https://rpc.holosol.xyz"
PUB = Ed25519PublicKey.from_public_bytes(bytes.fromhex(json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())["public_key_hex"]))
sys.path.insert(0, str(ROOT / "scripts"))
import holoio_onnx_server as srv  # noqa: E402


def raw(path: str, body):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"User-Agent": "holoio-constrained-conformance/1", "Content-Type": "application/json", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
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
    ev = {"schema": "holoio/constrained-output-conformance/1", "generated_unix": int(time.time()), "checks": {}, "details": {}}
    c = ev["checks"]
    srv_sess = srv.SESS  # local onnxruntime session for exact replay

    # 1. GBNF literal/alternation grammar
    gram = 'root ::= "{" "\\"ok\\"" ":" ("true" | "false") "}"'
    st, h, rawb = raw("/holoio/v1/onnx/constrained", {"grammar": gram, "max_tokens": 32})
    j = json.loads(rawb) if st == 200 else {}
    text = j.get("text") or ""
    rec = verify(h.get("x-holo-receipt"), rawb)
    out_bytes = bytes.fromhex(j.get("byte_hex") or "")
    local_out, local_trace, local_valid = srv.decode_constrained(srv_sess, [259], srv.parse_gbnf(gram), max_tokens=32)
    ev["details"]["gbnf_literal"] = {"status": st, "text": text, "valid": j.get("valid"), "bytes": j.get("bytes"), "receipt": rec, "local_replay_match": local_out == out_bytes, "trace_len": len(j.get("trace") or []), "local_trace_ids_match": [x.get("id") for x in (j.get("trace") or [])] == [x.get("id") for x in local_trace]}
    c["gbnf_literal_valid"] = st == 200 and j.get("valid") is True and bool(re.fullmatch(r'\{"ok":(true|false)\}', text))
    c["gbnf_literal_hashes"] = j.get("output_sha256") == hashlib.sha256(out_bytes).hexdigest() and j.get("grammar_sha256") == hashlib.sha256(gram.strip().encode()).hexdigest() and j.get("bytes") == len(out_bytes)
    c["gbnf_literal_receipt"] = rec
    c["gbnf_literal_exact_local_replay"] = local_valid and local_out == out_bytes and [x.get("id") for x in (j.get("trace") or [])] == [x.get("id") for x in local_trace]

    # determinism: same request twice identical bytes/trace
    st2, h2, rawb2 = raw("/holoio/v1/onnx/constrained", {"grammar": gram, "max_tokens": 32})
    j2 = json.loads(rawb2) if st2 == 200 else {}
    ev["details"]["determinism"] = {"same_text": j2.get("text") == text, "same_byte_hex": j2.get("byte_hex") == j.get("byte_hex"), "same_trace": j2.get("trace") == j.get("trace"), "receipt": verify(h2.get("x-holo-receipt"), rawb2)}
    c["gbnf_literal_deterministic"] = st2 == 200 and j2.get("text") == text and j2.get("byte_hex") == j.get("byte_hex") and j2.get("trace") == j.get("trace") and ev["details"]["determinism"]["receipt"]

    # 2. GBNF char class + repetition grammar
    gram2 = 'root ::= "[" [0-9] "-" [0-9] "]"'
    st, h, rawb = raw("/holoio/v1/onnx/constrained", {"grammar": gram2, "max_tokens": 16})
    j3 = json.loads(rawb) if st == 200 else {}
    text3 = j3.get("text") or ""
    out3 = bytes.fromhex(j3.get("byte_hex") or "")
    local3, trace3, valid3 = srv.decode_constrained(srv_sess, [259], srv.parse_gbnf(gram2), max_tokens=16)
    ev["details"]["gbnf_charset"] = {"status": st, "text": text3, "valid": j3.get("valid"), "receipt": verify(h.get("x-holo-receipt"), rawb), "local_replay_match": local3 == out3}
    c["gbnf_charset_valid"] = st == 200 and j3.get("valid") is True and bool(re.fullmatch(r"\[[0-9]-[0-9]\]", text3))
    c["gbnf_charset_receipt_and_replay"] = verify(h.get("x-holo-receipt"), rawb) and valid3 and local3 == out3

    # 3. JSON Schema constrained decode
    schema = {
        "type": "object",
        "properties": {
            "ok": {"type": "boolean"},
            "n": {"type": "integer", "minimum": 1, "maximum": 5},
            "name": {"type": "string", "minLength": 2, "maxLength": 2},
            "tags": {"type": "array", "minItems": 2, "maxItems": 2, "items": {"type": "string", "minLength": 1, "maxLength": 1}},
        },
        "required": ["ok", "n", "name", "tags"],
        "additionalProperties": False,
    }
    st, h, rawb = raw("/holoio/v1/onnx/json_schema", {"schema": schema, "max_tokens": 96})
    js = json.loads(rawb) if st == 200 else {}
    jtext = js.get("text") or ""
    jbytes = bytes.fromhex(js.get("byte_hex") or "")
    parsed = None
    schema_valid = False
    try:
        parsed = json.loads(jtext)
        jsonschema.validate(parsed, schema)
        schema_valid = True
    except Exception as e:
        ev["details"]["schema_parse_error"] = str(e)[:200]
    local_js, trace_js, valid_js = srv.decode_constrained(srv_sess, [259], srv.schema_to_ast(schema), max_tokens=96)
    ev["details"]["json_schema"] = {"status": st, "text": jtext, "valid": js.get("valid"), "parsed": parsed, "schema_valid": schema_valid, "receipt": verify(h.get("x-holo-receipt"), rawb), "local_replay_match": local_js == jbytes, "trace_ids_match": [x.get("id") for x in (js.get("trace") or [])] == [x.get("id") for x in trace_js]}
    c["json_schema_valid_instance"] = st == 200 and js.get("valid") is True and schema_valid
    c["json_schema_hashes"] = js.get("output_sha256") == hashlib.sha256(jbytes).hexdigest() and js.get("schema_sha256") == hashlib.sha256(json.dumps(schema, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    c["json_schema_receipt"] = verify(h.get("x-holo-receipt"), rawb)
    c["json_schema_exact_local_replay"] = valid_js and local_js == jbytes and [x.get("id") for x in (js.get("trace") or [])] == [x.get("id") for x in trace_js]

    # 4. JSON Schema enum/const/pattern
    schema2 = {"type": "object", "properties": {"mode": {"enum": ["a", "b", "c"]}, "code": {"type": "string", "pattern": "^[a-z]+$", "minLength": 3, "maxLength": 3}, "ok": {"const": True}}}
    st, h, rawb = raw("/holoio/v1/onnx/json_schema", {"schema": schema2, "max_tokens": 64})
    js2 = json.loads(rawb) if st == 200 else {}
    parsed2 = None
    schema2_valid = False
    try:
        parsed2 = json.loads(js2.get("text") or "")
        jsonschema.validate(parsed2, schema2)
        schema2_valid = True
    except Exception as e:
        ev["details"]["schema2_parse_error"] = str(e)[:200]
    local_js2, _, valid_js2 = srv.decode_constrained(srv_sess, [259], srv.schema_to_ast(schema2), max_tokens=64)
    ev["details"]["json_schema2"] = {"status": st, "text": js2.get("text"), "valid": js2.get("valid"), "parsed": parsed2, "schema_valid": schema2_valid, "receipt": verify(h.get("x-holo-receipt"), rawb), "local_replay_match": local_js2 == bytes.fromhex(js2.get("byte_hex") or "")}
    c["json_schema_enum_const_pattern_valid"] = st == 200 and js2.get("valid") is True and schema2_valid and verify(h.get("x-holo-receipt"), rawb) and valid_js2 and local_js2 == bytes.fromhex(js2.get("byte_hex") or "")

    # 5. OpenAI response_format json_schema / json_object via adapter
    key = pathlib.Path("/tmp/recovered_key.txt").read_text().strip()
    oa_schema = {"type": "object", "properties": {"ok": {"type": "boolean"}, "n": {"type": "integer"}}, "required": ["ok", "n"], "additionalProperties": False}
    oa_body = {"model": "holowire-qwen3.5-9b", "messages": [{"role": "user", "content": "Return JSON with ok true and n 7"}], "max_tokens": 160,
               "response_format": {"type": "json_schema", "json_schema": {"name": "ok_n", "schema": oa_schema, "strict": True}}}
    req = urllib.request.Request(BASE + "/v1/chat/completions", data=json.dumps(oa_body).encode(), headers={"Content-Type": "application/json", "Authorization": "Bearer " + key})
    with urllib.request.urlopen(req, timeout=120) as r:
        oa_raw = r.read(); oa_st = r.status; oa_h = {k.lower(): v for k, v in r.headers.items()}
    oaj = json.loads(oa_raw)
    oa_content = (((oaj.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
    oa_ok = False
    try:
        oa_parsed = json.loads(oa_content); jsonschema.validate(oa_parsed, oa_schema); oa_ok = True
    except Exception as e:
        ev["details"]["openai_rf_error"] = str(e)[:200]
    ev["details"]["openai_response_format"] = {"status": oa_st, "content": oa_content[:160], "validated_header": oa_h.get("x-holoio-schema-validated"), "receipt": verify(oa_h.get("x-holo-receipt"), oa_raw), "schema_valid": oa_ok}
    c["openai_response_format_json_schema"] = oa_st == 200 and oa_ok and oa_h.get("x-holoio-schema-validated") == "true" and verify(oa_h.get("x-holo-receipt"), oa_raw)
    try:
        import openai
        oc = openai.OpenAI(api_key=key, base_url=BASE + "/v1", timeout=120)
        orr = oc.chat.completions.create(model="holowire-qwen3.5-9b", messages=[{"role": "user", "content": "Return JSON with ok true and n 7"}], max_tokens=160,
                                         response_format={"type": "json_schema", "json_schema": {"name": "ok_n", "schema": oa_schema, "strict": True}})
        sdk_content = orr.choices[0].message.content or ""
        sdk_parsed = json.loads(sdk_content); jsonschema.validate(sdk_parsed, oa_schema)
        ev["details"]["openai_sdk_response_format"] = {"content": sdk_content[:160], "parsed": sdk_parsed}
        c["openai_sdk_response_format"] = True
    except Exception as e:
        ev["details"]["openai_sdk_response_format"] = {"error": type(e).__name__ + ": " + str(e)[:240]}
        c["openai_sdk_response_format"] = False
    # json_object
    jo_body = {"model": "holowire-qwen3.5-9b", "messages": [{"role": "user", "content": "Reply with a JSON object containing hello world"}], "max_tokens": 128, "response_format": {"type": "json_object"}}
    req = urllib.request.Request(BASE + "/v1/chat/completions", data=json.dumps(jo_body).encode(), headers={"Content-Type": "application/json", "Authorization": "Bearer " + key})
    with urllib.request.urlopen(req, timeout=120) as r:
        jo_raw = r.read(); jo_st = r.status; jo_h = {k.lower(): v for k, v in r.headers.items()}
    jo_content = (((json.loads(jo_raw).get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
    jo_ok = False
    try:
        jo_parsed = json.loads(jo_content); jo_ok = isinstance(jo_parsed, dict)
    except Exception:
        pass
    ev["details"]["openai_json_object"] = {"status": jo_st, "content": jo_content[:120], "validated_header": jo_h.get("x-holoio-schema-validated"), "receipt": verify(jo_h.get("x-holo-receipt"), jo_raw)}
    c["openai_response_format_json_object"] = jo_st == 200 and jo_ok and jo_h.get("x-holoio-schema-validated") == "true" and verify(jo_h.get("x-holo-receipt"), jo_raw)

    # 6. Gemini responseSchema / responseMimeType application/json
    gschema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}
    gbody = {"contents": [{"role": "user", "parts": [{"text": "Return JSON with ok true"}]}],
             "generationConfig": {"maxOutputTokens": 128, "responseMimeType": "application/json", "responseSchema": gschema}}
    req = urllib.request.Request(BASE + "/v1beta/models/holowire-qwen3.5-9b:generateContent?key=" + key, data=json.dumps(gbody).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        g_raw = r.read(); g_st = r.status; g_h = {k.lower(): v for k, v in r.headers.items()}
    gj = json.loads(g_raw)
    g_content = ((((gj.get("candidates") or [{}])[0].get("content") or {}).get("parts") or [{}])[0].get("text")) or ""
    g_ok = False
    try:
        g_parsed = json.loads(g_content); jsonschema.validate(g_parsed, gschema); g_ok = True
    except Exception:
        pass
    ev["details"]["gemini_response_schema"] = {"status": g_st, "content": g_content[:160], "validated_header": g_h.get("x-holoio-schema-validated"), "receipt": verify(g_h.get("x-holo-receipt"), g_raw)}
    c["gemini_response_schema_json"] = g_st == 200 and g_ok and g_h.get("x-holoio-schema-validated") == "true" and verify(g_h.get("x-holo-receipt"), g_raw)
    # gemini streaming structured
    gbody_s = dict(gbody, generationConfig=dict(gbody["generationConfig"]))
    req = urllib.request.Request(BASE + "/v1beta/models/holowire-qwen3.5-9b:streamGenerateContent?alt=sse&key=" + key, data=json.dumps(gbody_s).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        gs_raw = r.read(); gs_st = r.status; gs_h = {k.lower(): v for k, v in r.headers.items()}
    gs_txt = ""
    for ln in gs_raw.decode("utf-8", "replace").splitlines():
        if ln.startswith("data: "):
            try:
                chj = json.loads(ln[6:])
                for cand in chj.get("candidates") or []:
                    for pp in (cand.get("content") or {}).get("parts") or []:
                        gs_txt += str(pp.get("text") or "")
            except Exception:
                pass
    try:
        gs_parsed = json.loads(gs_txt); jsonschema.validate(gs_parsed, gschema); gs_ok = True
    except Exception:
        gs_ok = False
    ev["details"]["gemini_response_schema_stream"] = {"status": gs_st, "content": gs_txt[:160], "receipt": verify(gs_h.get("x-holo-receipt"), gs_raw), "schema_valid": gs_ok}
    c["gemini_response_schema_stream_json"] = gs_st == 200 and gs_ok and gs_h.get("x-holoio-schema-validated") == "true" and verify(gs_h.get("x-holo-receipt"), gs_raw)

    # 7. errors
    errs = {}
    st, _, rawb = raw("/holoio/v1/onnx/constrained", {"grammar": "root ::= ???", "max_tokens": 8}); errs["bad_grammar"] = st
    st, _, rawb = raw("/holoio/v1/onnx/constrained", {"grammar": "", "max_tokens": 8}); errs["empty_grammar"] = st
    st, _, rawb = raw("/holoio/v1/onnx/json_schema", {"schema": {"type": "frobnicate"}, "max_tokens": 8}); errs["unsupported_schema"] = st
    st, _, rawb = raw("/holoio/v1/onnx/json_schema", {"schema": schema, "prompt_ids": [999], "max_tokens": 8}); errs["bad_prompt_ids"] = st
    ev["details"]["errors"] = errs
    c["validation_400s"] = all(v == 400 for v in errs.values()) and len(errs) == 4

    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "constrained_output_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all": ev["all_checks_true"], "passed": sum(1 for v in c.values() if v), "total": len(c)}, indent=2))
    print(json.dumps({"gbnf": ev["details"]["gbnf_literal"]["text"], "gbnf2": ev["details"]["gbnf_charset"]["text"], "json_schema": ev["details"]["json_schema"]["text"], "json_schema2": ev["details"]["json_schema2"]["text"]}, indent=1))
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
