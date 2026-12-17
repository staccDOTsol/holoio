# HoloIO WebRTC data-channel transport

Service: holoio-webrtc.service on lt-1 and chi-1 (scripts/holoio_webrtc_server.py, aiortc 1.17.2 + aiohttp 3.14.5 in /opt/holoio-webrtc/lib).
Signaling: POST https://rpc.holosol.xyz/holoio/rtc/offer (Caddy -> 127.0.0.1:17450).
Health: GET https://rpc.holosol.xyz/holoio/rtc/health.
Evidence: results/webrtc_conformance.json (13/13 checks true), scripts/conformance_webrtc.py.

Protocol:
- Offer body {"sdp": "...", "type": "offer"}; session from Authorization: Bearer hs_... or X-Holosol-Session. Missing key 401, invalid SDP 400.
- Server answers with SDP including host candidates on public IP 84.32.151.122 and private interface; UDP media binds are forced into 20000-20099 by monkeypatching asyncio BaseEventLoop.create_datagram_endpoint for this process, and ufw allows 20000:20099/udp on lt-1 and chi-1.
- DataChannel JSON: {"type":"ping"} -> {"type":"pong","ts"}; {"type":"chat","model","messages"|"prompt","max_tokens"} -> start, delta..., done frames.
- done carries content_sha256, transcript_sha256, usage, credits_charged, quote_micro_usd, and hr1 Ed25519 receipt over canonical JSON of the start+delta events. Verified against pinned holo-gw pubkey.
- ICE connected/completed in 1.49s in the live conformance run; two chat turns verified on the same channel.

Honest limits: data-channel JSON only, no WebRTC audio/video tracks.
