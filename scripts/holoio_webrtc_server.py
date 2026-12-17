#!/usr/bin/env python3
"""HoloIO WebRTC data-channel transport server (aiortc + aiohttp).

Signaling: POST https://rpc.holosol.xyz/holoio/rtc/offer  {"sdp": "...", "type": "offer"}
  Authorization: Bearer hs_... (or X-Holosol-Session) carries the caller HoloSol key.
Data channel: after ICE connects, client opens/uses the DataChannel and sends JSON:
  {"type":"ping"} -> {"type":"pong","ts":...}
  {"type":"chat","model":...,"messages":[...]|"prompt":"...","max_tokens":N}
  -> {"type":"start",...}, {"type":"delta",...}, {"type":"done",...,"receipt":"hr1..."}
Receipt signs canonical JSON of the start+delta transcript; content_sha256 covers
the assembled answer. Paid calls route through aichat.fyi via holoio_openai_adapter.
"""
from __future__ import annotations

import asyncio
import json
import pathlib
import sys
import time
import uuid

HERE = pathlib.Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from aiohttp import web  # noqa: E402
from aiortc import RTCIceServer, RTCConfiguration, RTCPeerConnection, RTCSessionDescription  # noqa: E402

import holoio_openai_adapter as adapter  # noqa: E402

HOST = "127.0.0.1"
PORT = 17450
WEBRTC_UDP_PORT_MIN = 20000
WEBRTC_UDP_PORT_MAX = 20099
_PEERS: dict[str, dict] = {}
_port_cycle = None


def install_udp_port_range(lo: int = WEBRTC_UDP_PORT_MIN, hi: int = WEBRTC_UDP_PORT_MAX) -> None:
    """Force aioice ephemeral UDP binds (local port 0) into a fixed range opened in ufw."""
    global _port_cycle
    import itertools
    _port_cycle = itertools.cycle(range(lo, hi + 1))
    orig = asyncio.BaseEventLoop.create_datagram_endpoint
    if getattr(orig, "_holoio_ranged", False):
        return

    async def ranged(self, protocol_factory, local_addr=None, *args, **kwargs):
        if isinstance(local_addr, tuple) and len(local_addr) == 2 and local_addr[1] == 0:
            for _ in range(hi - lo + 1):
                p = next(_port_cycle)
                try:
                    return await orig(self, protocol_factory, local_addr=(local_addr[0], p), *args, **kwargs)
                except OSError:
                    continue
        return await orig(self, protocol_factory, local_addr=local_addr, *args, **kwargs)

    ranged._holoio_ranged = True
    asyncio.BaseEventLoop.create_datagram_endpoint = ranged


install_udp_port_range()


def _json(obj) -> str:
    return json.dumps(obj, separators=(",", ":"))


async def handle_message(state: dict, channel, raw):
    try:
        msg = json.loads(raw)
        if not isinstance(msg, dict):
            raise ValueError("object required")
    except Exception as e:
        channel.send(_json({"type": "error", "error": {"code": "invalid_json", "message": str(e)[:120]}}))
        return
    if msg.get("type") == "ping":
        ts = int(time.time())
        payload = {"type": "pong", "ts": ts}
        try:
            slot = await asyncio.get_running_loop().run_in_executor(None, adapter.finalized_slot)
            if slot > 0:
                canon = adapter.canonical_json(payload)
                hdr, _ = adapter.make_receipt_header(canon, adapter.sha256_hex("webrtc-pong"), adapter.sha256_hex(canon), "webrtc", "holoio-webrtc", slot)
                payload["receipt"] = hdr
        except Exception:
            pass
        channel.send(_json(payload))
        return
    msgs_in = msg.get("messages")
    if not isinstance(msgs_in, list):
        msgs_in = [{"role": "user", "content": str(msg.get("prompt") or "")}]
    sys_parts, conv = adapter.normalize_chat_messages(msgs_in)
    messages = ([{"role": "system", "content": " ".join(sys_parts)}] if sys_parts else []) + [m for m in conv if m.get("role") != "system"]
    if not messages:
        channel.send(_json({"type": "error", "error": {"code": "invalid_messages", "message": "messages or prompt required"}}))
        return
    model = str(msg.get("model") or adapter.DEFAULT_MODEL)
    max_tokens = int(msg.get("max_tokens") or 128)
    slot = await asyncio.get_running_loop().run_in_executor(None, adapter.finalized_slot)
    if slot <= 0:
        channel.send(_json({"type": "error", "error": {"code": "receipt_slot_unavailable", "message": "Finalized Solana slot unavailable"}}))
        return
    try:
        up = await asyncio.get_running_loop().run_in_executor(None, adapter.upstream_chat, state["session"], model, messages, max_tokens, None)
    except Exception as e:
        channel.send(_json({"type": "error", "error": {"code": "upstream_error", "message": str(e)[:200]}}))
        return
    if up.get("status") != 200:
        channel.send(_json({"type": "error", "error": {"code": "upstream_error", "status": up.get("status"), "upstream": up.get("json")}}))
        return
    uj = up["json"]
    content = (((uj.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
    resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
    usage = uj.get("usage") or {"prompt_tokens": 0, "completion_tokens": 0}
    if not usage.get("total_tokens"):
        usage["total_tokens"] = int(usage.get("prompt_tokens", 0)) + int(usage.get("completion_tokens", 0))
    cid = "rtc-" + uuid.uuid4().hex[:20]
    words = content.split(" ")
    chunks = []
    for i in range(0, len(words), 6):
        piece = " ".join(words[i:i + 6])
        if i + 6 < len(words):
            piece += " "
        chunks.append(piece)
    if not chunks:
        chunks = [""]
    events = [{"type": "start", "id": cid, "model": resolved, "sequence_number": 0}]
    seq = 1
    for piece in chunks:
        events.append({"type": "delta", "id": cid, "delta": piece, "sequence_number": seq})
        seq += 1
    transcript = json.dumps(events, sort_keys=True, separators=(",", ":")).encode()
    in_sha = adapter.sha256_hex(adapter.canonical_json({"model": model, "messages": messages, "max_tokens": max_tokens, "transport": "webrtc"}))
    out_sha = adapter.sha256_hex(content)
    hdr, _ = adapter.make_receipt_header(transcript, in_sha, out_sha, model, resolved, slot)
    for ev in events:
        channel.send(_json(ev))
    channel.send(_json({"type": "done", "id": cid, "model": resolved, "finish_reason": "stop", "usage": usage,
                        "sequence_number": seq, "content_sha256": out_sha, "transcript_sha256": adapter.sha256_hex(transcript),
                        "credits_charged": int(up["headers"].get("x-holosol-credits-charged") or 0),
                        "quote_micro_usd": int(up["headers"].get("x-holoio-price-micro-usd") or 0),
                        "receipt": hdr, "adapter": "holoio-webrtc"}))


async def offer(request):
    auth = request.headers.get("Authorization") or ""
    session = ""
    if auth.lower().startswith("bearer "):
        tok = auth.split(" ", 1)[1].strip()
        if adapter.SESSION_RE.match(tok):
            session = tok
    xs = (request.headers.get("X-Holosol-Session") or "").strip()
    if not session and adapter.SESSION_RE.match(xs):
        session = xs
    if not session:
        return web.json_response({"error": {"code": "missing_api_key", "message": "Provide Authorization: Bearer hs_... or X-Holosol-Session"}}, status=401)
    try:
        data = await request.json()
        sdp = data.get("sdp")
        typ = str(data.get("type") or "offer")
        if not sdp or typ != "offer" or not isinstance(sdp, str) or "v=0" not in sdp or "m=" not in sdp:
            raise ValueError("sdp and type=offer required")
    except Exception as e:
        return web.json_response({"error": {"code": "invalid_offer", "message": str(e)[:200]}}, status=400)
    pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    cid = "rtc_" + uuid.uuid4().hex[:16]
    state = {"session": session, "pc": pc, "channel": None}
    _PEERS[cid] = state

    @pc.on("datachannel")
    def on_datachannel(channel):
        state["channel"] = channel
        channel.on("message", lambda msg: asyncio.ensure_future(handle_message(state, channel, msg)))

    @pc.on("connectionstatechange")
    async def on_conn():
        if pc.connectionState in ("failed", "closed"):
            _PEERS.pop(cid, None)

    try:
        await pc.setRemoteDescription(RTCSessionDescription(sdp=sdp, type=typ))
        answer = await pc.createAnswer()
        await pc.setLocalDescription(answer)
        if pc.iceGatheringState != "complete":
            ev = asyncio.Event()

            @pc.on("icegatheringstatechange")
            def on_ice():
                if pc.iceGatheringState == "complete":
                    ev.set()
            try:
                await asyncio.wait_for(ev.wait(), timeout=5.0)
            except asyncio.TimeoutError:
                pass
        return web.json_response({"sdp": pc.localDescription.sdp, "type": pc.localDescription.type, "connection_id": cid,
                                  "adapter": "holoio-webrtc", "protocol": "webrtc-datachannel", "candidates": "embedded"})
    except Exception as e:
        _PEERS.pop(cid, None)
        try:
            await pc.close()
        except Exception:
            pass
        return web.json_response({"error": {"code": "sdp_error", "message": str(e)[:200]}}, status=400)


async def health(request):
    body = _json({"ok": True, "service": "holoio-webrtc/1", "active_peers": len(_PEERS), "transport": "webrtc-datachannel"}).encode()
    headers = {"X-Holoio-Adapter": "holoio-webrtc"}
    try:
        slot = await asyncio.get_running_loop().run_in_executor(None, adapter.finalized_slot)
        if slot > 0:
            hdr, _ = adapter.make_receipt_header(body, adapter.sha256_hex("/holoio/rtc/health"), adapter.sha256_hex(body), "webrtc", "holoio-webrtc", slot)
            headers["X-Holo-Receipt"] = hdr
    except Exception:
        pass
    return web.Response(body=body, content_type="application/json", headers=headers)


def make_app():
    app = web.Application()
    app.router.add_post("/holoio/rtc/offer", offer)
    app.router.add_get("/holoio/rtc/health", health)
    app.router.add_get("/health", health)
    return app


if __name__ == "__main__":
    web.run_app(make_app(), host=HOST, port=PORT, print=None)
