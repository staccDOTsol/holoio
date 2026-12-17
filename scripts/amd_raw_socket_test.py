"""Send a model-synthesized raw IPv4+UDP packet through a real raw socket (Windows admin).

On Windows SOCK_RAW + IP_HDRINCL requires Administrator; AMD shell has an elevated token.
Receiver is an ordinary UDP socket: proves the model's raw bytes traverse a real socket
stack, not just a parser/validator.
"""
import json
import os
import socket
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from holoio.wire import ip4_to_bytes, build_udp


def main():
    payload = b"HOLOIO-RAW-WIRE-OK"
    recv_port = 17499
    got = []
    ready = threading.Event()

    def receiver():
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("0.0.0.0", recv_port))
        s.settimeout(3.0)
        ready.set()
        try:
            data, peer = s.recvfrom(4096)
            got.append((data, peer))
        except Exception as e:  # noqa: BLE001
            got.append(("timeout:" + str(e), ("", 0)))
        s.close()

    t = threading.Thread(target=receiver, daemon=True)
    t.start(); ready.wait(2); time.sleep(0.2)

    out = {"payload": payload.decode(), "recv_port": recv_port, "attempts": []}
    for dst_ip in ["127.0.0.1", "192.168.2.10"]:
        pkt = build_udp(ip4_to_bytes("127.0.0.1"), ip4_to_bytes(dst_ip), 40001, recv_port, payload)
        attempt = {"dst": dst_ip, "packet_hex": pkt.hex(), "len": len(pkt)}
        try:
            rs = socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_RAW)
            rs.setsockopt(socket.IPPROTO_IP, socket.IP_HDRINCL, 1)
            rs.settimeout(3.0)
            n = rs.sendto(pkt, (dst_ip, 0))
            attempt["sent_bytes"] = n
            rs.close()
        except Exception as e:  # noqa: BLE001
            attempt["error"] = f"{type(e).__name__}: {e}"
        out["attempts"].append(attempt)
    t.join(4.0)
    out["received"] = [{"data": (d.decode(errors="replace") if isinstance(d, bytes) else d),
                        "peer": list(p)} for d, p in got]
    out["success"] = any(isinstance(d, bytes) and d == payload for d, _ in got)
    print(json.dumps(out))


if __name__ == "__main__":
    main()
