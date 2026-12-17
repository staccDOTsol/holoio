#!/usr/bin/env python3
"""HoloIO gRPC server (holoio.v1.HoloIO: Chat, ChatStream, Embed).

Listens on 127.0.0.1:17440 (h2c behind Caddy TLS at rpc.holosol.xyz:443).
Caller HoloSol prepaid key in gRPC metadata: authorization: Bearer hs_... or
x-holosol-session: hs_... Paid calls route through aichat.fyi via
holoio_openai_adapter.upstream_chat. Every reply carries an Ed25519 hr1 receipt
over a canonical JSON payload and in trailing metadata x-holo-receipt.
"""
from __future__ import annotations

import json
import pathlib
import sys
import time
import uuid
from concurrent import futures

HERE = pathlib.Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import grpc  # noqa: E402

import holoio_pb2  # noqa: E402
import holoio_pb2_grpc  # noqa: E402
import holoio_openai_adapter as adapter  # noqa: E402

HOST = "127.0.0.1"
PORT = 17440
SESSION_RE = adapter.SESSION_RE


def canon(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def meta_session(context) -> str:
    md = {k.lower(): v for k, v in context.invocation_metadata()}
    auth = md.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        tok = auth.split(" ", 1)[1].strip()
        if SESSION_RE.match(tok):
            return tok
    xs = (md.get("x-holosol-session") or "").strip()
    if SESSION_RE.match(xs):
        return xs
    return ""


def build_messages(req) -> list[dict]:
    raw = [{"role": m.role or "user", "content": m.content or ""} for m in req.messages]
    if not raw and req.prompt:
        raw = [{"role": "user", "content": req.prompt}]
    sys_parts, conv = adapter.normalize_chat_messages(raw)
    if sys_parts:
        return [{"role": "system", "content": " ".join(sys_parts)}] + [m for m in conv if m.get("role") != "system"]
    return conv


def split_chunks(content: str) -> list[str]:
    words = content.split(" ")
    chunks = []
    for i in range(0, len(words), 6):
        piece = " ".join(words[i:i + 6])
        if i + 6 < len(words):
            piece += " "
        chunks.append(piece)
    return chunks or [""]


class HoloIOServicer(holoio_pb2_grpc.HoloIOServicer):
    def _upstream(self, req, context):
        session = meta_session(context)
        if not session:
            context.abort(grpc.StatusCode.UNAUTHENTICATED, "missing HoloSol prepaid key: metadata authorization: Bearer hs_... or x-holosol-session")
        messages = build_messages(req)
        if not messages:
            context.abort(grpc.StatusCode.INVALID_ARGUMENT, "messages or prompt required")
        model = str(req.model or adapter.DEFAULT_MODEL)
        max_tokens = int(req.max_tokens or 256)
        slot = adapter.finalized_slot()
        if slot <= 0:
            context.abort(grpc.StatusCode.UNAVAILABLE, "finalized Solana slot unavailable")
        up = adapter.upstream_chat(session, model, messages, max_tokens, None)
        if up["status"] != 200:
            err = up.get("json") or {}
            msg = ((err.get("error") or {}).get("message") if isinstance(err, dict) else None) or f"upstream HTTP {up['status']}"
            code = grpc.StatusCode.UNAUTHENTICATED if up["status"] in (401, 402, 403) else (grpc.StatusCode.RESOURCE_EXHAUSTED if up["status"] == 429 else grpc.StatusCode.INTERNAL)
            context.abort(code, str(msg)[:300])
        return session, messages, model, max_tokens, slot, up

    @staticmethod
    def _usage(up) -> dict:
        uj = up.get("json") or {}
        u = uj.get("usage") or {}
        pt = int(u.get("prompt_tokens") or 0)
        ct = int(u.get("completion_tokens") or 0)
        return {"prompt_tokens": pt, "completion_tokens": ct, "total_tokens": int(u.get("total_tokens") or (pt + ct))}

    def Chat(self, request, context):
        _session, messages, model, max_tokens, slot, up = self._upstream(request, context)
        uj = up["json"]
        content = (((uj.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
        resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
        usage = self._usage(up)
        cid = "grpc-" + uuid.uuid4().hex[:20]
        payload = {"id": cid, "model": resolved, "content": content, "finish_reason": "stop", "usage": usage}
        in_sha = adapter.sha256_hex(canon({"model": model, "messages": messages, "max_tokens": max_tokens}))
        out_sha = adapter.sha256_hex(content)
        hdr, _ = adapter.make_receipt_header(canon(payload), in_sha, out_sha, model, resolved, slot)
        context.set_trailing_metadata((("x-holo-receipt", hdr), ("x-holoio-adapter", "grpc-holoio-v1")))
        try:
            credits = int(up["headers"].get("x-holosol-credits-charged") or 0)
            quote = int(up["headers"].get("x-holoio-price-micro-usd") or 0)
        except Exception:
            credits, quote = 0, 0
        return holoio_pb2.ChatReply(
            id=cid, model=model, resolved_model=resolved, content=content, finish_reason="stop",
            usage=holoio_pb2.Usage(**usage), content_sha256=out_sha, receipt=hdr,
            credits_charged=credits, quote_micro_usd=quote,
        )

    def ChatStream(self, request, context):
        _session, messages, model, max_tokens, slot, up = self._upstream(request, context)
        uj = up["json"]
        content = (((uj.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
        resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
        usage = self._usage(up)
        cid = "grpc-" + uuid.uuid4().hex[:20]
        chunks = split_chunks(content)
        events = [{"id": cid, "model": resolved, "sequence_number": 0, "delta": ""}]
        for i, piece in enumerate(chunks, start=1):
            events.append({"id": cid, "model": resolved, "sequence_number": i, "delta": piece})
        transcript = canon(events)
        in_sha = adapter.sha256_hex(canon({"model": model, "messages": messages, "max_tokens": max_tokens, "stream": True}))
        out_sha = adapter.sha256_hex(content)
        hdr, _ = adapter.make_receipt_header(transcript, in_sha, out_sha, model, resolved, slot)
        for ev in events:
            yield holoio_pb2.ChatChunk(id=cid, model=resolved, sequence_number=ev["sequence_number"], delta=ev["delta"], done=False)
        context.set_trailing_metadata((("x-holo-receipt", hdr), ("x-holoio-adapter", "grpc-holoio-v1")))
        yield holoio_pb2.ChatChunk(
            id=cid, model=resolved, sequence_number=len(events), delta="", done=True, finish_reason="stop",
            usage=holoio_pb2.Usage(**usage), receipt=hdr, content_sha256=out_sha, transcript_sha256=adapter.sha256_hex(transcript),
        )

    def Embed(self, request, context):
        session = meta_session(context)
        if not session:
            context.abort(grpc.StatusCode.UNAUTHENTICATED, "missing HoloSol prepaid key in metadata")
        inputs = list(request.inputs) or ([request.prompt] if getattr(request, "prompt", "") else [])
        if not inputs:
            context.abort(grpc.StatusCode.INVALID_ARGUMENT, "inputs must be non-empty")
        dims = max(8, min(int(request.dimensions or 256), 1024))
        model = str(request.model or "holoio-embed-hash-256")
        slot = adapter.finalized_slot()
        if slot <= 0:
            context.abort(grpc.StatusCode.UNAVAILABLE, "finalized Solana slot unavailable")
        vecs = [adapter.deterministic_embed(t, dims) for t in inputs]
        tokens = sum(adapter.dot_tokens(t) for t in inputs)
        payload = {"model": model, "inputs": inputs, "dimensions": dims, "embeddings": vecs}
        in_sha = adapter.sha256_hex(canon({"model": model, "inputs": inputs, "dimensions": dims}))
        out_sha = adapter.sha256_hex(canon(vecs))
        hdr, _ = adapter.make_receipt_header(canon(payload), in_sha, out_sha, model, model, slot)
        context.set_trailing_metadata((("x-holo-receipt", hdr), ("x-holoio-adapter", "grpc-holoio-v1")))
        return holoio_pb2.EmbedReply(
            model=model,
            embeddings=[holoio_pb2.Embedding(values=v, index=i) for i, v in enumerate(vecs)],
            prompt_tokens=tokens,
            receipt=hdr,
        )


def main():
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=16), options=[("grpc.max_send_message_length", 8 * 1024 * 1024), ("grpc.max_receive_message_length", 8 * 1024 * 1024)])
    holoio_pb2_grpc.add_HoloIOServicer_to_server(HoloIOServicer(), server)
    server.add_insecure_port(f"{HOST}:{PORT}")
    server.start()
    print(json.dumps({"service": "holoio-grpc/1", "host": HOST, "port": PORT, "service_name": "holoio.v1.HoloIO"}), flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        server.stop(0)


if __name__ == "__main__":
    main()
