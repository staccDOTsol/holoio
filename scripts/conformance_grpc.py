#!/usr/bin/env python3
"""HoloIO gRPC transport conformance (grpc.secure_channel to rpc.holosol.xyz:443).

Checks unary Chat, server-streaming ChatStream start/delta/done order, Embed,
Ed25519 hr1 receipts over canonical JSON payloads (and transcript for streams),
trailing metadata x-holo-receipt, usage/credits/quote fields, and
UNAUTHENTICATED error shape when metadata is missing.
"""
from __future__ import annotations

import base64
import hashlib
import json
import pathlib
import sys
import time

import grpc
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import holoio_pb2  # noqa: E402
import holoio_pb2_grpc  # noqa: E402

KEY = pathlib.Path("/tmp/recovered_key.txt").read_text().strip()
TARGET = "rpc.holosol.xyz:443"
MODEL = "holowire-qwen3.5-9b"
PUB = Ed25519PublicKey.from_public_bytes(bytes.fromhex(json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())["public_key_hex"]))


def canon(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def verify(hdr: str | None, payload_obj) -> dict:
    if not hdr or not hdr.startswith("hr1."):
        return {"ok": False, "error": "missing"}
    try:
        _, kid, pb64, sb64 = hdr.split(".")
        pad = lambda x: x + "=" * (-len(x) % 4)  # noqa: E731
        PUB.verify(base64.urlsafe_b64decode(pad(sb64)), f"hr1.{kid}.{pb64}".encode())
        rc = json.loads(base64.urlsafe_b64decode(pad(pb64)))
        body_hex = hashlib.sha256(canon(payload_obj)).hexdigest()
        return {"ok": rc.get("body") == body_hex and rc.get("slot", 0) > 0, "body_ok": rc.get("body") == body_hex, "slot": rc.get("slot"), "kid": kid}
    except Exception as e:
        return {"ok": False, "error": str(e)[:120]}


def main() -> int:
    ev = {"schema": "holoio/grpc-conformance/1", "generated_unix": int(time.time()), "target": TARGET, "checks": {}, "details": {}}
    c = ev["checks"]
    creds = grpc.ssl_channel_credentials()
    channel = grpc.secure_channel(TARGET, creds)
    stub = holoio_pb2_grpc.HoloIOStub(channel)
    md = (("authorization", "Bearer " + KEY),)

    # unary Chat
    try:
        r, call = stub.Chat.with_call(holoio_pb2.ChatRequest(model=MODEL, prompt="Reply with one word: hello", max_tokens=16), metadata=md, timeout=150)
        trailing = dict(call.trailing_metadata())
        payload = {"id": r.id, "model": r.model, "content": r.content, "finish_reason": r.finish_reason,
                   "usage": {"prompt_tokens": r.usage.prompt_tokens, "completion_tokens": r.usage.completion_tokens, "total_tokens": r.usage.total_tokens}}
        rec = verify(r.receipt, payload)
        ev["details"]["chat"] = {"id": r.id, "model": r.model, "resolved_model": r.resolved_model, "content": r.content[:80], "usage": payload["usage"],
                                 "credits": r.credits_charged, "quote_micro_usd": r.quote_micro_usd, "receipt": rec, "trailing_has_receipt": bool(trailing.get("x-holo-receipt"))}
        c["grpc_chat_ok"] = bool(r.content.strip()) and bool(r.id) and bool(r.resolved_model)
        c["grpc_chat_usage_and_billing"] = r.usage.total_tokens > 0 and r.credits_charged > 0 and r.quote_micro_usd > 0
        c["grpc_chat_receipt"] = rec.get("ok") is True
        c["grpc_chat_trailing_metadata"] = trailing.get("x-holo-receipt") == r.receipt and trailing.get("x-holoio-adapter") == "grpc-holoio-v1"
    except Exception as e:
        ev["details"]["chat"] = {"error": type(e).__name__ + ": " + str(e)[:300]}
        for k in ("grpc_chat_ok", "grpc_chat_usage_and_billing", "grpc_chat_receipt", "grpc_chat_trailing_metadata"):
            c[k] = False

    # server-streaming ChatStream
    try:
        chunks = list(stub.ChatStream(holoio_pb2.ChatRequest(model=MODEL, prompt="Reply with one word: hello", max_tokens=16), metadata=md, timeout=150))
        not_done = [ch for ch in chunks if not ch.done]
        done = next((ch for ch in chunks if ch.done), None)
        seqs = [ch.sequence_number for ch in not_done]
        content = "".join(ch.delta for ch in not_done)
        events = [{"id": ch.id, "model": ch.model, "sequence_number": ch.sequence_number, "delta": ch.delta} for ch in not_done]
        transcript = canon(events)
        rec = verify((done.receipt if done else None), events)
        ev["details"]["chat_stream"] = {"chunks": len(chunks), "seqs": seqs, "content": content[:80], "done_seq": done.sequence_number if done else None,
                                        "transcript_sha_match": bool(done) and done.transcript_sha256 == hashlib.sha256(transcript).hexdigest(),
                                        "done_receipt": rec, "trailing_metadata": dict(context_trailing) if False else None}
        c["grpc_stream_sequence"] = len(not_done) >= 2 and seqs == list(range(len(not_done))) and not_done[0].delta == "" and bool(done) and done.sequence_number == len(not_done)
        c["grpc_stream_content_assembled"] = bool(content.strip()) and bool(done) and done.content_sha256 == hashlib.sha256(content.encode()).hexdigest() and (done.finish_reason if done else None) == "stop"
        c["grpc_stream_transcript_and_receipt"] = bool(done) and done.transcript_sha256 == hashlib.sha256(transcript).hexdigest() and rec.get("ok") is True
        c["grpc_stream_usage"] = bool(done) and done.usage.total_tokens > 0
    except Exception as e:
        ev["details"]["chat_stream"] = {"error": type(e).__name__ + ": " + str(e)[:300]}
        for k in ("grpc_stream_sequence", "grpc_stream_content_assembled", "grpc_stream_transcript_and_receipt", "grpc_stream_usage"):
            c[k] = False

    # Embed
    try:
        inputs = ["Paris is the capital of France.", "Bananas are a yellow fruit."]
        r = stub.Embed(holoio_pb2.EmbedRequest(model="holoio-embed-hash-256", inputs=inputs, dimensions=32), metadata=md, timeout=60)
        vecs = [list(e.values) for e in r.embeddings]
        payload = {"model": r.model, "inputs": inputs, "dimensions": 32, "embeddings": vecs}
        rec = verify(r.receipt, payload)
        ev["details"]["embed"] = {"count": len(vecs), "dims": len(vecs[0]) if vecs else 0, "prompt_tokens": r.prompt_tokens, "receipt": rec}
        c["grpc_embed_shape"] = len(vecs) == 2 and len(vecs[0]) == 32 and vecs[0] != vecs[1] and r.prompt_tokens > 0
        c["grpc_embed_receipt"] = rec.get("ok") is True
    except Exception as e:
        ev["details"]["embed"] = {"error": type(e).__name__ + ": " + str(e)[:300]}
        c["grpc_embed_shape"] = False
        c["grpc_embed_receipt"] = False

    # missing metadata error
    try:
        stub.Chat(holoio_pb2.ChatRequest(model=MODEL, prompt="hi", max_tokens=8), timeout=30)
        ev["details"]["missing_auth"] = {"error": "no error raised"}
        c["grpc_missing_auth_unauthenticated"] = False
    except grpc.RpcError as e:
        ev["details"]["missing_auth"] = {"code": str(e.code()), "details": e.details()[:160]}
        c["grpc_missing_auth_unauthenticated"] = e.code() == grpc.StatusCode.UNAUTHENTICATED

    channel.close()
    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "grpc_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all": ev["all_checks_true"], "passed": sum(1 for v in c.values() if v), "total": len(c)}, indent=2))
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
