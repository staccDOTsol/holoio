#!/usr/bin/env python3
"""Conformance for native provider shapes, Gemini Live, files/batches, Bedrock, Vertex.

Live against https://rpc.holosol.xyz:
  - Cohere /v2/chat JSON + SSE
  - OpenAI-compatible provider aliases (mistral, groq, together, deepseek, xai, openrouter)
  - Azure /openai/deployments/{deployment}/chat/completions with api-key header
  - Gemini Live API WebSocket (setup, clientContent, serverContent, setupComplete)
  - OpenAI Files + Batches (multipart and JSON, official openai SDK files/batches round trip)
  - Gemini Files upload/list/get/delete
  - Bedrock Converse JSON and ConverseStream AWS eventstream binary framing (CRC32 verified)
  - Vertex :predict and :generateContent
  - hr1 Ed25519 receipts on every response.
"""
from __future__ import annotations

import base64
import hashlib
import json
import pathlib
import struct
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

import websocket
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

ROOT = pathlib.Path(__file__).resolve().parents[1]
KEY = pathlib.Path("/tmp/recovered_key.txt").read_text().strip()
BASE = "https://rpc.holosol.xyz"
MODEL = "holowire-qwen3.5-9b"
PUB = Ed25519PublicKey.from_public_bytes(bytes.fromhex(json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())["public_key_hex"]))


def canon(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def raw(method: str, path: str, body=None, headers=None, raw_body: bytes | None = None, content_type: str | None = None):
    h = {"User-Agent": "holoio-provider-conformance/1", "Accept": "application/json"}
    if headers:
        h.update(headers)
    data = None
    if raw_body is not None:
        data = raw_body
        if content_type:
            h.setdefault("Content-Type", content_type)
    elif body is not None:
        data = json.dumps(body).encode()
        h.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=150) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()


def _parse_hr1(hdr: str | None):
    if not hdr or not hdr.startswith("hr1."):
        return None
    try:
        _, kid, pb64, sb64 = hdr.split(".")
        pad = lambda x: x + "=" * (-len(x) % 4)  # noqa: E731
        PUB.verify(base64.urlsafe_b64decode(pad(sb64)), f"hr1.{kid}.{pb64}".encode())
        return json.loads(base64.urlsafe_b64decode(pad(pb64)))
    except Exception:
        return None


def verify(rc: dict | None, data: bytes) -> bool:
    if not rc:
        return False
    return rc.get("body") == hashlib.sha256(data).hexdigest() and rc.get("slot", 0) > 0


def decode_aws_frames(rawb: bytes):
    frames = []
    i = 0
    while i + 12 <= len(rawb):
        total, hlen = struct.unpack("!II", rawb[i:i + 8])
        prelude = rawb[i:i + 8]
        (prelude_crc,) = struct.unpack("!I", rawb[i + 8:i + 12])
        if zlib.crc32(prelude) & 0xFFFFFFFF != prelude_crc:
            return frames, False
        msg = rawb[i:i + total]
        body_crc = struct.unpack("!I", msg[-4:])[0]
        if zlib.crc32(msg[:-4]) & 0xFFFFFFFF != body_crc:
            return frames, False
        hstart = 12
        hend = 12 + hlen
        headers = {}
        p = hstart
        while p < hend:
            nl = msg[p]; p += 1
            name = msg[p:p + nl].decode(); p += nl
            typ = msg[p]; p += 1
            if typ == 7:
                (vl,) = struct.unpack("!H", msg[p:p + 2]); p += 2
                val = msg[p:p + vl].decode(); p += vl
                headers[name] = val
            else:
                break
        payload = json.loads(msg[hend:-4].decode("utf-8"))
        frames.append((headers, payload))
        i += total
    return frames, True


def main() -> int:
    ev = {"schema": "holoio/provider-shapes-conformance/1", "generated_unix": int(time.time()), "checks": {}, "details": {}}
    c = ev["checks"]
    auth = {"Authorization": "Bearer " + KEY}

    # ---------------- Cohere native /v2/chat ----------------
    st, h, rawb = raw("POST", "/v2/chat", {"model": MODEL, "messages": [{"role": "user", "content": "Reply with one word: hello"}], "max_tokens": 16}, auth)
    j = json.loads(rawb)
    txt = "".join(b.get("text", "") for b in (((j.get("message") or {}).get("content")) or []) if isinstance(b, dict))
    ev["details"]["cohere_chat"] = {"status": st, "finish_reason": j.get("finish_reason"), "text": txt[:80], "usage": j.get("usage"), "receipt": verify(_parse_hr1(h.get("x-holo-receipt")), rawb)}
    c["cohere_chat_json"] = st == 200 and bool(txt.strip()) and j.get("finish_reason") == "COMPLETE" and int((((j.get("usage") or {}).get("billed_units") or {}).get("input_tokens") or 0)) > 0
    c["cohere_chat_receipt"] = verify(_parse_hr1(h.get("x-holo-receipt")), rawb)

    st, h, rawb = raw("POST", "/v2/chat", {"model": MODEL, "messages": [{"role": "user", "content": "Reply with one word: hello"}], "max_tokens": 16, "stream": True}, dict(auth, Accept="text/event-stream"))
    tx = rawb.decode("utf-8", "replace")
    evs = {}
    cur = None
    for ln in tx.splitlines():
        if ln.startswith("event: "):
            cur = ln[7:].strip()
        elif ln.startswith("data: ") and cur:
            try:
                evs.setdefault(cur, []).append(json.loads(ln[6:]))
            except Exception:
                pass
    stream_txt = "".join(((o.get("delta") or {}).get("message") or {}).get("content", {}).get("text", "") for o in evs.get("content-delta", []))
    ev["details"]["cohere_chat_stream"] = {"status": st, "events": list(evs.keys()), "text": stream_txt[:80], "receipt": verify(_parse_hr1(h.get("x-holo-receipt")), rawb)}
    c["cohere_chat_stream_sse"] = st == 200 and "message-start" in evs and len(evs.get("content-delta", [])) >= 1 and "message-end" in evs and bool(stream_txt.strip())
    c["cohere_chat_stream_receipt"] = verify(_parse_hr1(h.get("x-holo-receipt")), rawb)

    # ---------------- provider aliases ----------------
    aliases = ["/mistral/v1/chat/completions", "/groq/openai/v1/chat/completions", "/together/v1/chat/completions", "/deepseek/chat/completions", "/xai/v1/chat/completions", "/openrouter/api/v1/chat/completions"]
    alias_res = {}
    for p in aliases:
        st, h, rawb = raw("POST", p, {"model": MODEL, "messages": [{"role": "user", "content": "Reply with one word: hello"}], "max_tokens": 16}, auth)
        try:
            j = json.loads(rawb)
        except Exception:
            j = {}
        txt = (((j.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
        alias_res[p] = {"status": st, "object": j.get("object"), "text": txt[:40], "receipt": verify(_parse_hr1(h.get("x-holo-receipt")), rawb)}
    ev["details"]["provider_aliases"] = alias_res
    c["provider_aliases_chat"] = all(v["status"] == 200 and v["object"] == "chat.completion" and bool(v["text"].strip()) for v in alias_res.values())
    c["provider_aliases_receipts"] = all(v["receipt"] for v in alias_res.values())

    # ---------------- Azure deployments path ----------------
    st, h, rawb = raw("POST", "/openai/deployments/" + urllib.parse.quote(MODEL) + "/chat/completions?api-version=2024-10-21",
                      {"messages": [{"role": "user", "content": "Reply with one word: hello"}], "max_tokens": 16}, {"api-key": KEY})
    try:
        j = json.loads(rawb)
    except Exception:
        j = {}
    txt = (((j.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
    ev["details"]["azure_chat"] = {"status": st, "text": txt[:60], "receipt": verify(_parse_hr1(h.get("x-holo-receipt")), rawb), "error": j.get("error")}
    c["azure_deployments_chat"] = st == 200 and bool(txt.strip()) and j.get("object") == "chat.completion"
    c["azure_deployments_receipt"] = verify(_parse_hr1(h.get("x-holo-receipt")), rawb)

    # ---------------- Gemini Live API WebSocket ----------------
    try:
        live_url = "wss://rpc.holosol.xyz/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent?key=" + urllib.parse.quote(KEY)
        ws = websocket.create_connection(live_url, header=["User-Agent: holoio-provider-conformance/1"], timeout=30)
        ws.send(json.dumps({"setup": {"model": "models/" + MODEL, "generationConfig": {"maxOutputTokens": 16}}}))
        setup_resp = json.loads(ws.recv())
        ws.send(json.dumps({"clientContent": {"turns": [{"role": "user", "parts": [{"text": "Reply with one word: hello"}]}], "turnComplete": True}}))
        msgs = []
        deadline = time.time() + 120
        while time.time() < deadline:
            ws.settimeout(max(1.0, deadline - time.time()))
            m = json.loads(ws.recv())
            msgs.append(m)
            if (m.get("serverContent") or {}).get("turnComplete"):
                break
        text = "".join(p.get("text", "") for m in msgs for p in ((m.get("serverContent") or {}).get("modelTurn") or {}).get("parts", []))
        transcript = canon([{"serverContent": m["serverContent"]} for m in msgs if "serverContent" in m])
        final = msgs[-1] if msgs else {}
        holo = final.get("holoio") or {}
        rc = _parse_hr1(holo.get("receipt"))
        rec_ok = bool(rc) and rc.get("body") == hashlib.sha256(transcript).hexdigest() and rc.get("slot", 0) > 0 and holo.get("transcriptSha256") == hashlib.sha256(transcript).hexdigest()
        ev["details"]["gemini_live"] = {"setup": setup_resp, "messages": len(msgs), "text": text[:80], "usage": final.get("usageMetadata"), "receipt": rec_ok}
        c["gemini_live_setup_complete"] = setup_resp.get("setupComplete") == {}
        c["gemini_live_text_turn"] = bool(text.strip()) and bool(final.get("serverContent", {}).get("turnComplete")) and int((final.get("usageMetadata") or {}).get("totalTokenCount") or 0) > 0
        c["gemini_live_receipt"] = rec_ok
        # second turn on same socket
        ws.send(json.dumps({"clientContent": {"turns": [{"role": "user", "parts": [{"text": "Reply with one word: world"}]}], "turnComplete": True}}))
        msgs2 = []
        deadline = time.time() + 120
        while time.time() < deadline:
            ws.settimeout(max(1.0, deadline - time.time()))
            m = json.loads(ws.recv())
            msgs2.append(m)
            if (m.get("serverContent") or {}).get("turnComplete"):
                break
        text2 = "".join(p.get("text", "") for m in msgs2 for p in ((m.get("serverContent") or {}).get("modelTurn") or {}).get("parts", []))
        ev["details"]["gemini_live_turn2"] = {"messages": len(msgs2), "text": text2[:80], "has_receipt": bool((msgs2[-1].get("holoio") or {}).get("receipt")) if msgs2 else False}
        c["gemini_live_second_turn"] = bool(text2.strip()) and bool(msgs2) and bool((msgs2[-1].get("holoio") or {}).get("receipt"))
        ws.close()
        ws_no = websocket.create_connection("wss://rpc.holosol.xyz/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent", header=["User-Agent: holoio-provider-conformance/1"], timeout=30)
        ws_no.send(json.dumps({"setup": {"model": "models/" + MODEL}}))
        _ = ws_no.recv()
        ws_no.send(json.dumps({"clientContent": {"turns": [{"role": "user", "parts": [{"text": "hi"}]}], "turnComplete": True}}))
        errmsg = json.loads(ws_no.recv())
        ev["details"]["gemini_live_missing_key"] = errmsg
        c["gemini_live_missing_key_error"] = (errmsg.get("error") or {}).get("code") == "missing_api_key"
        ws_no.close()
    except Exception as e:
        ev["details"]["gemini_live_error"] = type(e).__name__ + ": " + str(e)[:300]
        for k in ("gemini_live_setup_complete", "gemini_live_text_turn", "gemini_live_receipt", "gemini_live_second_turn", "gemini_live_missing_key_error"):
            c[k] = False

    # ---------------- OpenAI Files + Batches ----------------
    lines = [
        {"custom_id": "r1", "method": "POST", "url": "/v1/chat/completions", "body": {"model": MODEL, "messages": [{"role": "user", "content": "Reply with one word: alpha"}], "max_tokens": 16}},
        {"custom_id": "r2", "method": "POST", "url": "/v1/chat/completions", "body": {"model": MODEL, "messages": [{"role": "user", "content": "Reply with one word: beta"}], "max_tokens": 16}},
    ]
    jsonl = ("\n".join(json.dumps(x, separators=(",", ":")) for x in lines) + "\n").encode()
    boundary = "----holoioTestBoundary98765"
    mp = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"purpose\"\r\n\r\nbatch\r\n"
          f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"batch_in.jsonl\"\r\nContent-Type: application/jsonl\r\n\r\n").encode() + jsonl + f"\r\n--{boundary}--\r\n".encode()
    st, h, rawb = raw("POST", "/v1/files", raw_body=mp, content_type=f"multipart/form-data; boundary={boundary}", headers=auth)
    try:
        jf = json.loads(rawb)
    except Exception:
        jf = {}
    fid = jf.get("id")
    ev["details"]["openai_files_multipart"] = {"status": st, "file": jf, "receipt": verify(_parse_hr1(h.get("x-holo-receipt")), rawb)}
    c["files_multipart_upload"] = st == 200 and str(fid or "").startswith("file_") and jf.get("bytes") == len(jsonl) and jf.get("purpose") == "batch"
    c["files_multipart_receipt"] = verify(_parse_hr1(h.get("x-holo-receipt")), rawb)
    st, h, rawb = raw("GET", "/v1/files/" + str(fid))
    c["files_get_meta"] = st == 200 and json.loads(rawb).get("id") == fid
    st, h, rawb = raw("GET", "/v1/files/" + str(fid) + "/content")
    c["files_get_content"] = st == 200 and rawb == jsonl
    st, h, rawb = raw("POST", "/v1/batches", {"input_file_id": fid, "endpoint": "/v1/chat/completions", "completion_window": "24h"}, auth)
    try:
        jb = json.loads(rawb)
    except Exception:
        jb = {}
    bid = jb.get("id")
    ev["details"]["openai_batch"] = {"status": st, "batch": {k: jb.get(k) for k in ("id", "status", "output_file_id", "request_counts", "endpoint")}, "receipt": verify(_parse_hr1(h.get("x-holo-receipt")), rawb)}
    c["batches_create_completed"] = st == 200 and jb.get("object") == "batch" and jb.get("status") == "completed" and (jb.get("request_counts") or {}).get("completed") == 2 and str(jb.get("output_file_id") or "").startswith("file_")
    c["batches_create_receipt"] = verify(_parse_hr1(h.get("x-holo-receipt")), rawb)
    st, h, rawb = raw("GET", "/v1/batches/" + str(bid))
    c["batches_retrieve"] = st == 200 and json.loads(rawb).get("id") == bid and json.loads(rawb).get("status") == "completed"
    st, h, rawb = raw("GET", "/v1/files/" + str(jb.get("output_file_id") or "") + "/content")
    out_lines = [json.loads(x) for x in rawb.decode().splitlines() if x.strip()] if st == 200 else []
    ev["details"]["batch_output"] = {"status": st, "lines": len(out_lines), "custom_ids": [x.get("custom_id") for x in out_lines],
                                     "texts": [((((x.get("response") or {}).get("body") or {}).get("choices") or [{}])[0].get("message") or {}).get("content", "")[:40] for x in out_lines]}
    c["batch_output_jsonl"] = st == 200 and len(out_lines) == 2 and sorted(x.get("custom_id") for x in out_lines) == ["r1", "r2"] and all((x.get("response") or {}).get("status_code") == 200 and bool((((((x.get("response") or {}).get("body") or {}).get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()) for x in out_lines)

    # JSON file upload mixing embeddings + chat, batch both endpoints
    mixed = [
        {"custom_id": "emb1", "method": "POST", "url": "/v1/embeddings", "body": {"model": "holoio-embed-hash-256", "input": ["hello world", "second text"], "dimensions": 32}},
        {"custom_id": "chat1", "method": "POST", "url": "/v1/chat/completions", "body": {"model": MODEL, "messages": [{"role": "user", "content": "Reply with one word: gamma"}], "max_tokens": 16}},
    ]
    st, h, rawb = raw("POST", "/v1/files", {"filename": "mixed.jsonl", "purpose": "batch", "content": mixed}, auth)
    jf2 = json.loads(rawb) if st == 200 else {}
    mfid = jf2.get("id")
    st2, h2, rawb2 = raw("POST", "/v1/batches", {"input_file_id": mfid, "endpoint": "/v1/chat/completions", "completion_window": "24h"}, auth)
    jb2 = json.loads(rawb2) if st2 == 200 else {}
    st3, h3, rawb3 = raw("GET", "/v1/files/" + str(jb2.get("output_file_id") or "") + "/content")
    mlines = [json.loads(x) for x in rawb3.decode().splitlines() if x.strip()] if st3 == 200 else []
    emb_ok = any(x.get("custom_id") == "emb1" and len(((((x.get("response") or {}).get("body") or {}).get("data") or [{}])[0].get("embedding") or [])) == 32 for x in mlines)
    chat_ok = any(x.get("custom_id") == "chat1" and bool((((((x.get("response") or {}).get("body") or {}).get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()) for x in mlines)
    ev["details"]["mixed_batch"] = {"json_upload_receipt": verify(_parse_hr1(h.get("x-holo-receipt")), rawb), "batch_status": jb2.get("status"), "lines": len(mlines), "emb_ok": emb_ok, "chat_ok": chat_ok}
    c["files_json_upload_and_mixed_batch"] = st == 200 and bool(mfid) and st2 == 200 and jb2.get("status") == "completed" and emb_ok and chat_ok

    # official openai SDK files + batches round trip
    try:
        import openai
        oc = openai.OpenAI(api_key=KEY, base_url=BASE + "/v1", timeout=150)
        f = oc.files.create(file=("sdk_batch.jsonl", jsonl, "application/jsonl"), purpose="batch")
        b = oc.batches.create(input_file_id=f.id, endpoint="/v1/chat/completions", completion_window="24h")
        b2 = oc.batches.retrieve(b.id)
        content = oc.files.content(b2.output_file_id)
        out_text = getattr(content, "text", None) or content.read().decode()
        sdk_lines = [json.loads(x) for x in out_text.splitlines() if x.strip()]
        ev["details"]["openai_sdk_files_batches"] = {"file_id": f.id, "batch_id": b.id, "status": b2.status, "counts": getattr(b2, "request_counts", None).model_dump() if getattr(b2, "request_counts", None) else None, "output_lines": len(sdk_lines)}
        c["openai_sdk_files_batches"] = f.id.startswith("file_") and b2.status == "completed" and len(sdk_lines) == 2
        df = oc.files.delete(f.id)
        c["openai_sdk_file_delete"] = bool(getattr(df, "deleted", False))
    except Exception as e:
        ev["details"]["openai_sdk_files_batches"] = {"error": type(e).__name__ + ": " + str(e)[:300]}
        c["openai_sdk_files_batches"] = False
        c["openai_sdk_file_delete"] = False

    # Gemini Files upload (multipart) + get + delete
    gbound = "----holoioGeminiBoundary123"
    gmp = (f"--{gbound}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"doc.txt\"\r\nContent-Type: text/plain\r\n\r\n").encode() + b"hello gemini files" + f"\r\n--{gbound}--\r\n".encode() if False else None
    # build multipart with correct bytes
    gmp = (f"--{gbound}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"doc.txt\"\r\nContent-Type: text/plain\r\n\r\n".encode() + b"hello gemini files" + f"\r\n--{gbound}--\r\n".encode())
    st, h, rawb = raw("POST", "/upload/v1beta/files?key=" + urllib.parse.quote(KEY), raw_body=gmp, content_type=f"multipart/form-data; boundary={gbound}")
    try:
        jg = json.loads(rawb)
    except Exception:
        jg = {}
    gf = jg.get("file") or {}
    gname = gf.get("name") or ""
    gid = gname.split("/")[-1] if gname else ""
    ev["details"]["gemini_files_upload"] = {"status": st, "name": gname, "state": gf.get("state"), "sizeBytes": gf.get("sizeBytes"), "receipt": verify(_parse_hr1(h.get("x-holo-receipt")), rawb), "error": jg.get("error")}
    c["gemini_files_upload"] = st == 200 and gname.startswith("files/") and gf.get("state") == "ACTIVE" and str(gf.get("sizeBytes")) == str(len(b"hello gemini files"))
    c["gemini_files_receipt"] = verify(_parse_hr1(h.get("x-holo-receipt")), rawb)
    st, h, rawb = raw("GET", "/v1beta/files/" + gid)
    c["gemini_files_get"] = st == 200 and json.loads(rawb).get("name") == gname
    st, h, rawb = raw("POST", "/v1beta/files?key=" + urllib.parse.quote(KEY), {"displayName": "json-doc", "mimeType": "application/json", "content": base64.b64encode(b'{"a":1}').decode()})
    c["gemini_files_json_upload"] = st == 200 and (json.loads(rawb).get("file") or {}).get("displayName") == "json-doc"
    st, h, rawb = raw("DELETE", "/v1beta/files/" + gid)
    c["gemini_files_delete"] = st == 200

    # ---------------- Bedrock Converse + ConverseStream ----------------
    bbody = {"messages": [{"role": "user", "content": [{"text": "Reply with one word: hello"}]}], "inferenceConfig": {"maxTokens": 16}}
    st, h, rawb = raw("POST", "/model/" + urllib.parse.quote(MODEL, safe=".-_") + "/converse", bbody, auth)
    try:
        jbd = json.loads(rawb)
    except Exception:
        jbd = {}
    btxt = "".join(cblock.get("text", "") for cblock in ((((jbd.get("output") or {}).get("message") or {}).get("content")) or []) if isinstance(cblock, dict))
    payload_no_holo = {k: jbd.get(k) for k in ("output", "stopReason", "usage", "metrics")}
    rc = _parse_hr1(h.get("x-holo-receipt"))
    ev["details"]["bedrock_converse"] = {"status": st, "text": btxt[:80], "stopReason": jbd.get("stopReason"), "usage": jbd.get("usage"), "receipt": verify(rc, canon(payload_no_holo)), "holoio": jbd.get("holoio")}
    c["bedrock_converse_json"] = st == 200 and bool(btxt.strip()) and jbd.get("stopReason") == "end_turn" and int((jbd.get("usage") or {}).get("totalTokens") or 0) > 0
    c["bedrock_converse_receipt"] = verify(rc, canon(payload_no_holo)) and bool((jbd.get("holoio") or {}).get("receipt"))

    st, h, rawb = raw("POST", "/model/" + urllib.parse.quote(MODEL, safe=".-_") + "/converse-stream", bbody, auth)
    frames, crc_ok = decode_aws_frames(rawb) if st == 200 else ([], False)
    ftypes = [f[0].get(":event-type") for f in frames]
    bstream_txt = "".join((f[1].get("delta") or {}).get("text", "") for f in frames if f[0].get(":event-type") == "contentBlockDelta")
    meta = next((f[1] for f in frames if f[0].get(":event-type") == "metadata"), {})
    t_events = [{"event": f[0].get(":event-type"), "payload": f[1]} for f in frames if f[0].get(":event-type") != "metadata"]
    t_bytes = canon(t_events)
    mrc = _parse_hr1((meta.get("holoio") or {}).get("receipt"))
    rec_ok = bool(mrc) and mrc.get("body") == hashlib.sha256(t_bytes).hexdigest() and (meta.get("holoio") or {}).get("transcriptSha256") == hashlib.sha256(t_bytes).hexdigest()
    ev["details"]["bedrock_converse_stream"] = {"status": st, "ct": h.get("content-type"), "crc_ok": crc_ok, "event_types": ftypes, "text": bstream_txt[:80], "usage": meta.get("usage"), "receipt": rec_ok}
    c["bedrock_converse_stream_eventstream"] = st == 200 and "application/vnd.amazon.eventstream" in (h.get("content-type") or "") and crc_ok and ftypes[:1] == ["messageStart"] and ftypes[-2:] == ["messageStop", "metadata"] and "contentBlockDelta" in ftypes and bool(bstream_txt.strip())
    c["bedrock_converse_stream_receipt"] = rec_ok and int((meta.get("usage") or {}).get("totalTokens") or 0) > 0

    # ---------------- Vertex predict + generateContent ----------------
    vp = "/v1/projects/holoio-test/locations/us-central1/publishers/google/models/" + urllib.parse.quote(MODEL, safe=".-_")
    st, h, rawb = raw("POST", vp + ":predict", {"instances": [{"prompt": "Reply with one word: hello"}], "parameters": {"maxOutputTokens": 16}}, auth)
    try:
        jv = json.loads(rawb)
    except Exception:
        jv = {}
    preds = jv.get("predictions") or []
    vt = (preds[0].get("content") if preds else "") or ""
    ev["details"]["vertex_predict"] = {"status": st, "text": vt[:80], "modelVersion": jv.get("modelVersion"), "receipt": verify(_parse_hr1(h.get("x-holo-receipt")), rawb), "error": jv.get("error")}
    c["vertex_predict"] = st == 200 and len(preds) == 1 and bool(vt.strip()) and bool(jv.get("modelVersion"))
    c["vertex_predict_receipt"] = verify(_parse_hr1(h.get("x-holo-receipt")), rawb)
    st, h, rawb = raw("POST", vp + ":generateContent", {"contents": [{"role": "user", "parts": [{"text": "Reply with one word: hello"}]}], "generationConfig": {"maxOutputTokens": 16}}, auth)
    try:
        jvg = json.loads(rawb)
    except Exception:
        jvg = {}
    vgt = "".join(p.get("text", "") for p in ((((jvg.get("candidates") or [{}])[0].get("content") or {}).get("parts")) or []) if isinstance(p, dict))
    ev["details"]["vertex_generate"] = {"status": st, "text": vgt[:80], "receipt": verify(_parse_hr1(h.get("x-holo-receipt")), rawb)}
    c["vertex_generate_content"] = st == 200 and bool(vgt.strip())
    c["vertex_generate_receipt"] = verify(_parse_hr1(h.get("x-holo-receipt")), rawb)

    # ---------------- missing key errors ----------------
    st1, _, _ = raw("POST", "/v2/chat", {"model": MODEL, "messages": [{"role": "user", "content": "hi"}]})
    st2, _, _ = raw("POST", "/v1/files", {"filename": "x.jsonl", "purpose": "batch", "content": []})
    st3, _, _ = raw("POST", "/model/" + MODEL + "/converse", bbody)
    ev["details"]["missing_key"] = {"cohere": st1, "files": st2, "bedrock": st3}
    c["new_paths_missing_key_401"] = st1 == 401 and st2 == 401 and st3 == 401

    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "provider_shapes_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all": ev["all_checks_true"], "passed": sum(1 for v in c.values() if v), "total": len(c)}, indent=2))
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
