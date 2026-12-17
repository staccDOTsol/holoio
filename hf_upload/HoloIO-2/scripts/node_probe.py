"""Run on any node (mac1/mac2/amd): probes all HOLOIO daemons over real sockets.

Uses only stdlib + holoio transport/client/wire helpers (NumPy needed for wire).
Writes JSON with outputs, checks and per-request latency.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from holoio.client import udp_request, tcp_request
from holoio.protocol import (
    CMD_INFO, CMD_ECHO, CMD_HOLO_RT, CMD_UDP_ECHO, CMD_BT_MSG, CMD_CTX,
    CMD_BT_HS, CMD_TRACKER, CMD_ONION, CMD_FRAME,
)
from holoio.wire import ip4_to_bytes, build_udp, parse_udp


def timed(fn):
    t0 = time.time()
    r = fn()
    return r, round((time.time() - t0) * 1000.0, 2)


def probe_target(node: str, target: str, host: str, udp_port=17400, tcp_port=17401):
    res = {"node": node, "target": target, "host": host, "checks": {}, "latency_ms": {}, "samples": {}}
    # UDP info
    (st, body), ms = timed(lambda: udp_request(host, udp_port, CMD_INFO, b""))
    res["latency_ms"]["udp_info"] = ms
    info = json.loads(body) if st == 0 else {}
    res["checks"]["udp_info"] = st == 0 and info.get("format") == "holoio-1"
    res["info"] = info
    # UDP raw byte echo (learned transformer)
    payload = f"{node}->{target} \x00\xff".encode()
    (st, body), ms = timed(lambda: udp_request(host, udp_port, CMD_ECHO, payload))
    res["latency_ms"]["udp_echo"] = ms
    res["checks"]["udp_echo"] = st == 0 and body == payload  # exact ok may be False if model glitch; recorded honestly
    res["samples"]["udp_echo"] = {"in": payload.hex(), "out": body.hex(), "exact": body == payload}
    # UDP holo roundtrip
    hol = bytes([(i * 7 + 3) % 256 for i in range(48)])
    (st, body), ms = timed(lambda: udp_request(host, udp_port, CMD_HOLO_RT, hol))
    res["latency_ms"]["udp_holo"] = ms
    res["checks"]["udp_holo_rt"] = st == 0 and body[:-4] == hol
    import struct
    res["samples"]["udp_holo"] = {"exact": body[:-4] == hol, "score": round(struct.unpack(">f", body[-4:])[0], 4)}
    # UDP wire IPv4+UDP echo (circuits)
    dg = build_udp(ip4_to_bytes("10.9.8.7"), ip4_to_bytes("10.1.2.3"), 12345, 17400,
                   f"wire-{node}-to-{target}".encode())
    (st, body), ms = timed(lambda: udp_request(host, udp_port, CMD_UDP_ECHO, dg))
    res["latency_ms"]["udp_wire_echo"] = ms
    try:
        pu = parse_udp(body)
        ok = (st == 0 and pu["payload"] == f"wire-{node}-to-{target}".encode() and pu["checksum_ok"]
              and pu["ip"]["checksum_ok"] and pu["sport"] == 17400 and pu["dport"] == 12345)
    except Exception:
        ok = False; pu = None
    res["checks"]["udp_wire_echo"] = ok
    res["samples"]["udp_wire_echo"] = {"ok": ok, "len": len(body), "hex_prefix": body.hex()[:40]}
    # UDP bittorrent message
    args = bytes(range(12))
    (st, body), ms = timed(lambda: udp_request(host, udp_port, CMD_BT_MSG, b"\x06" + args))
    res["latency_ms"]["udp_bt_msg"] = ms
    res["checks"]["udp_bt_msg"] = st == 0 and body == b"\x00\x00\x00\x0d\x06" + args
    # UDP in-context temporary recall
    src = bytes([0xaa, 1, 2, 3, 4, 0xbb, 5, 6, 7, 8, 0xaa])
    (st, body), ms = timed(lambda: udp_request(host, udp_port, CMD_CTX, src))
    res["latency_ms"]["udp_ctx"] = ms
    res["checks"]["udp_ctx"] = st == 0 and body == bytes([1, 2, 3, 4])
    # UDP frame
    fp = f"{node[:4]}{target[:4]}".encode()
    (st, body), ms = timed(lambda: udp_request(host, udp_port, CMD_FRAME, fp))
    res["latency_ms"]["udp_frame"] = ms
    res["checks"]["udp_frame"] = st == 0 and body == bytes([len(fp)]) + fp
    # TCP BitTorrent handshake
    ih = bytes([(i * 13 + 5) % 256 for i in range(40)])
    (st, body), ms = timed(lambda: tcp_request(host, tcp_port, CMD_BT_HS, ih))
    res["latency_ms"]["tcp_bt_hs"] = ms
    res["checks"]["tcp_bt_hs"] = st == 0 and body == b"\x13BitTorrent protocol" + b"\x00" * 8 + ih
    res["samples"]["tcp_bt_hs"] = {"len": len(body), "hex": body.hex() if len(body) <= 70 else body.hex()[:140]}
    # TCP tracker
    peer = bytes([192, 168, 2, 41, 0x1a, 0xe1])
    (st, body), ms = timed(lambda: tcp_request(host, tcp_port, CMD_TRACKER, peer))
    res["latency_ms"]["tcp_tracker"] = ms
    res["checks"]["tcp_tracker"] = st == 0 and body == b"d8:intervali1800e5:peers6:" + peer + b"e"
    # TCP onion derivation
    seed = bytes(range(32))
    (st, body), ms = timed(lambda: tcp_request(host, tcp_port, CMD_ONION, seed))
    res["latency_ms"]["tcp_onion"] = ms
    host_out = body.split(b"\x00", 1)[0] if st == 0 else b""
    res["checks"]["tcp_onion"] = st == 0 and host_out.endswith(b".onion") and len(host_out) == 62
    res["samples"]["tcp_onion"] = {"hostname": host_out.decode(errors="replace"), "len": len(body)}
    res["ok"] = all(res["checks"].values())
    res["checks_passed"] = f"{sum(1 for v in res['checks'].values() if v)}/{len(res['checks'])}"
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--node", required=True)
    ap.add_argument("--targets", required=True, help="comma list name=host")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    out = {"node": args.node, "ts": time.time(), "targets": {}}
    for item in args.targets.split(","):
        name, host = item.split("=", 1)
        out["targets"][name] = probe_target(args.node, name, host)
    text = json.dumps(out, indent=2)
    if args.out:
        os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
        with open(args.out, "w") as f:
            f.write(text)
    for name, r in out["targets"].items():
        print(f"{args.node} -> {name}({r['host']}): {r['checks_passed']} checks, "
              f"info={r['info'].get('backend','?')}/step{r['info'].get('step','?')} "
              f"lat_ms={r['latency_ms']}")


if __name__ == "__main__":
    main()
