#!/usr/bin/env python3
"""HoloIO WebRTC data-channel conformance against https://rpc.holosol.xyz/holoio/rtc.

Uses aiortc client: creates peer connection with a DataChannel, posts SDP offer to
/holoio/rtc/offer with Authorization Bearer, applies answer, waits for ICE +
DataChannel open, then verifies ping/pong, two chat turns, frame order, canonical
transcript sha256, Ed25519 hr1 receipt over transcript bytes, usage and credits.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import pathlib
import sys
import time
import urllib.error
import urllib.request

import aiohttp
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

ROOT = pathlib.Path(__file__).resolve().parents[1]
KEY = pathlib.Path("/tmp/recovered_key.txt").read_text().strip()
BASE = "https://rpc.holosol.xyz"
OFFER_URL = BASE + "/holoio/rtc/offer"
MODEL = "holowire-qwen3.5-9b"
PUB = Ed25519PublicKey.from_public_bytes(bytes.fromhex(json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())["public_key_hex"]))


def canon(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def verify(hdr: str | None, transcript: bytes) -> dict:
    if not hdr or not hdr.startswith("hr1."):
        return {"ok": False, "error": "missing"}
    try:
        _, kid, pb64, sb64 = hdr.split(".")
        pad = lambda x: x + "=" * (-len(x) % 4)  # noqa: E731
        PUB.verify(base64.urlsafe_b64decode(pad(sb64)), f"hr1.{kid}.{pb64}".encode())
        rc = json.loads(base64.urlsafe_b64decode(pad(pb64)))
        body_hex = hashlib.sha256(transcript).hexdigest()
        return {"ok": rc.get("body") == body_hex and rc.get("slot", 0) > 0, "body_ok": rc.get("body") == body_hex, "slot": rc.get("slot"), "kid": kid}
    except Exception as e:
        return {"ok": False, "error": str(e)[:120]}


async def wait_ice(pc, timeout=6.0):
    if pc.iceGatheringState == "complete":
        return True
    ev = asyncio.Event()

    @pc.on("icegatheringstatechange")
    def on_state():
        if pc.iceGatheringState == "complete":
            ev.set()
    try:
        await asyncio.wait_for(ev.wait(), timeout=timeout)
        return True
    except asyncio.TimeoutError:
        return pc.iceGatheringState == "complete"


def sdp_summary(sdp: str) -> dict:
    cands = [ln for ln in (sdp or "").splitlines() if ln.startswith("a=candidate:")]
    return {"candidates": len(cands), "has_public_ip": any("84.32.151.122" in ln for ln in cands), "sample": cands[:2]}


async def post_offer(sdp: str, typ: str, headers: dict):
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as sess:
        async with sess.post(OFFER_URL, json={"sdp": sdp, "type": typ}, headers=headers) as r:
            return r.status, await r.json()


async def main() -> int:
    ev = {"schema": "holoio/webrtc-conformance/1", "generated_unix": int(time.time()), "offer_url": OFFER_URL, "checks": {}, "details": {}}
    c = ev["checks"]

    # health
    try:
        req = urllib.request.Request(BASE + "/holoio/rtc/health", headers={"User-Agent": "holoio-webrtc-conformance/1"})
        with urllib.request.urlopen(req, timeout=15) as r:
            hj = json.loads(r.read())
        ev["details"]["health"] = hj
        c["webrtc_health_ok"] = r.status == 200 and hj.get("ok") is True and hj.get("service") == "holoio-webrtc/1"
    except Exception as e:
        ev["details"]["health"] = {"error": str(e)[:200]}
        c["webrtc_health_ok"] = False

    # missing key + invalid offer
    pc0 = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    pc0.createDataChannel("x")
    await pc0.setLocalDescription(await pc0.createOffer())
    await wait_ice(pc0)
    st_noauth, j_noauth = await post_offer(pc0.localDescription.sdp, pc0.localDescription.type, {})
    await pc0.close()
    ev["details"]["missing_key"] = {"status": st_noauth, "error": (j_noauth or {}).get("error")}
    c["webrtc_missing_key_401"] = st_noauth == 401 and ((j_noauth or {}).get("error") or {}).get("code") == "missing_api_key"
    st_bad, j_bad = await post_offer("not-a-valid-sdp", "offer", {"Authorization": "Bearer " + KEY})
    ev["details"]["invalid_offer"] = {"status": st_bad, "error": (j_bad or {}).get("error")}
    c["webrtc_invalid_offer_400"] = st_bad == 400

    # full peer connection
    pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    channel = pc.createDataChannel("holoio")
    inbox: asyncio.Queue = asyncio.Queue()
    opened = asyncio.Event()
    closed = asyncio.Event()

    @channel.on("open")
    def on_open():
        opened.set()

    @channel.on("close")
    def on_close():
        closed.set()

    @channel.on("message")
    def on_message(msg):
        try:
            inbox.put_nowait(json.loads(msg))
        except Exception:
            inbox.put_nowait({"_raw": str(msg)[:200]})

    offer = await pc.createOffer()
    await pc.setLocalDescription(offer)
    await wait_ice(pc)
    client_sdp = sdp_summary(pc.localDescription.sdp)
    ev["details"]["client_sdp"] = client_sdp
    t_offer = time.time()
    st, ans = await post_offer(pc.localDescription.sdp, pc.localDescription.type, {"Authorization": "Bearer " + KEY})
    ev["details"]["answer"] = {"status": st, "type": (ans or {}).get("type"), "connection_id": (ans or {}).get("connection_id"), "adapter": (ans or {}).get("adapter"), "server_sdp": sdp_summary((ans or {}).get("sdp") or ""), "error": (ans or {}).get("error")}
    c["webrtc_offer_answer"] = st == 200 and (ans or {}).get("type") == "answer" and bool((ans or {}).get("sdp")) and bool((ans or {}).get("connection_id"))
    if st == 200:
        await pc.setRemoteDescription(RTCSessionDescription(sdp=ans["sdp"], type=ans["type"]))
        try:
            await asyncio.wait_for(opened.wait(), timeout=25)
        except asyncio.TimeoutError:
            pass
    ev["details"]["connection"] = {"pc_state": pc.connectionState, "ice_state": pc.iceConnectionState, "channel_ready": channel.readyState if hasattr(channel, "readyState") else None, "opened": opened.is_set(), "time_to_open_s": round(time.time() - t_offer, 3)}
    c["webrtc_datachannel_opened"] = opened.is_set() and pc.connectionState == "connected"
    c["webrtc_ice_connected"] = pc.iceConnectionState in ("connected", "completed")

    if opened.is_set():
        # ping/pong
        channel.send(json.dumps({"type": "ping"}))
        pong = await asyncio.wait_for(inbox.get(), timeout=10)
        pong_payload = {"type": "pong", "ts": pong.get("ts")}
        pong_rec = verify(pong.get("receipt"), canon(pong_payload))
        ev["details"]["pong"] = {"type": pong.get("type"), "ts": pong.get("ts"), "receipt": pong_rec}
        c["webrtc_ping_pong"] = pong.get("type") == "pong" and int(pong.get("ts") or 0) > 0
        c["webrtc_pong_receipt"] = pong_rec.get("ok") is True

        async def chat(text: str, max_tokens: int = 16):
            t0 = time.time()
            channel.send(json.dumps({"model": MODEL, "messages": [{"role": "user", "content": text}], "max_tokens": max_tokens}))
            frames = []
            done = None
            deadline = time.time() + 120
            while time.time() < deadline:
                m = await asyncio.wait_for(inbox.get(), timeout=max(1.0, deadline - time.time()))
                if m.get("type") == "error":
                    return frames, m, round((time.time() - t0) * 1000, 2)
                if m.get("type") == "done":
                    done = m
                    break
                frames.append(m)
            return frames, done, round((time.time() - t0) * 1000, 2)

        frames, done, ms1 = await chat("Reply with one word: hello")
        events = [f for f in frames if f.get("type") in ("start", "delta")]
        seqs = [f.get("sequence_number") for f in events]
        content = "".join(f.get("delta", "") for f in events if f.get("type") == "delta")
        transcript = canon(events)
        rec = verify((done or {}).get("receipt"), transcript)
        ev["details"]["chat1"] = {"ms": ms1, "frames": len(events), "seqs": seqs, "content": content[:80], "done": {k: (v if k != "receipt" else (str(v or "")[:32] + "...")) for k, v in (done or {}).items()},
                                  "transcript_sha_match": bool(done) and done.get("transcript_sha256") == hashlib.sha256(transcript).hexdigest(), "receipt": rec}
        c["webrtc_frames_sequence"] = bool(events) and events[0].get("type") == "start" and seqs == list(range(len(seqs))) and any(f.get("type") == "delta" for f in events) and bool((done or {}).get("id")) and (done or {}).get("finish_reason") == "stop"
        c["webrtc_content_assembled"] = bool(content.strip()) and (done or {}).get("content_sha256") == hashlib.sha256(content.encode()).hexdigest()
        c["webrtc_transcript_sha256"] = bool(done) and done.get("transcript_sha256") == hashlib.sha256(transcript).hexdigest()
        c["webrtc_hr1_receipt_verified"] = rec.get("ok") is True
        c["webrtc_usage_and_credits"] = int(((done or {}).get("usage") or {}).get("total_tokens") or 0) > 0 and int((done or {}).get("credits_charged") or 0) > 0 and int((done or {}).get("quote_micro_usd") or 0) > 0

        frames2, done2, ms2 = await chat("Reply with one word: world")
        events2 = [f for f in frames2 if f.get("type") in ("start", "delta")]
        content2 = "".join(f.get("delta", "") for f in events2 if f.get("type") == "delta")
        rec2 = verify((done2 or {}).get("receipt"), canon(events2))
        ev["details"]["chat2"] = {"ms": ms2, "content": content2[:80], "receipt": rec2, "id_differs": bool(done2) and (done2 or {}).get("id") != (done or {}).get("id")}
        c["webrtc_second_turn"] = bool(content2.strip()) and rec2.get("ok") is True and bool(done2) and (done2 or {}).get("id") != (done or {}).get("id")
    else:
        for k in ("webrtc_datachannel_opened", "webrtc_ice_connected", "webrtc_ping_pong", "webrtc_frames_sequence", "webrtc_content_assembled", "webrtc_transcript_sha256", "webrtc_hr1_receipt_verified", "webrtc_usage_and_credits", "webrtc_second_turn"):
            c.setdefault(k, False)

    try:
        await pc.close()
    except Exception:
        pass
    c.setdefault("webrtc_ice_connected", False)

    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "webrtc_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all": ev["all_checks_true"], "passed": sum(1 for v in c.values() if v), "total": len(c)}, indent=2))
    print(json.dumps({"connection": ev["details"].get("connection"), "answer": ev["details"].get("answer"), "chat1": ev["details"].get("chat1")}, indent=1)[:1600])
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    try:
        rc = asyncio.run(main())
    except Exception as e:
        print("FATAL", type(e).__name__, str(e)[:400])
        rc = 1
    raise SystemExit(rc)
