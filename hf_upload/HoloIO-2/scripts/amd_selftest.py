"""AMD/Windows NumPy-backend self test: prints JSON with deterministic outputs.

Run from the holoio project root with any Python that has NumPy (no MLX needed):
  python scripts/amd_selftest.py [checkpoint]
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from holoio.runtime import HoloIO
from holoio.protocol import *


def main():
    ckpt = sys.argv[1] if len(sys.argv) > 1 else "results/holoio_phase1_packed.safetensors"
    if not os.path.exists(ckpt):
        ckpt = "results/holoio_phase1_packed.safetensors"
    rt = HoloIO(ckpt, name="amd")
    info = json.loads(rt.handle(CMD_INFO, b""))
    out = {"info": info, "results": {}}
    fixed = {
        "echo": (CMD_ECHO, b"hello from amd \x00\xff!"),
        "frame": (CMD_FRAME, b"abc123"),
        "bt_hs": (CMD_BT_HS, bytes(range(40))),
        "bt_msg": (CMD_BT_MSG, b"\x07" + bytes(range(16))),
        "tracker": (CMD_TRACKER, bytes([1, 2, 3, 4, 0x1a, 0xe1])),
        "ctx": (CMD_CTX, bytes([0xaa, 1, 2, 3, 4, 0xbb, 5, 6, 7, 8, 0xaa])),
        "onion": (CMD_ONION, bytes(range(32))),
        "holo_rt": (CMD_HOLO_RT, bytes(range(48))),
    }
    for name, (cmd, payload) in fixed.items():
        out["results"][name] = rt.handle(cmd, payload).hex()
    # delta ram temp write/read
    rt.handle(CMD_MEM_W, (7).to_bytes(2, "big") + b"amd-temp-ram-value-0000000000")
    out["results"]["mem_r"] = rt.handle(CMD_MEM_R, (7).to_bytes(2, "big")).hex()
    # wire packets (pure python, verify internal checks)
    from holoio.wire import ip4_to_bytes, build_tcp, build_ipv4, build_udp, parse_tcp, parse_udp, TCP_SYN
    syn = build_ipv4(ip4_to_bytes("192.168.2.25"), ip4_to_bytes("192.168.2.10"), 6,
                     build_tcp(ip4_to_bytes("192.168.2.25"), ip4_to_bytes("192.168.2.10"),
                               54321, 80, 1000, 0, TCP_SYN, 64240))
    synack = rt.handle(CMD_TCP_SYNACK, syn)
    pt = parse_tcp(synack)
    out["tcp_synack"] = {"hex": synack.hex(), "checksum_ok": pt["checksum_ok"], "ip_ok": pt["ip"]["checksum_ok"],
                         "flags": pt["flags"], "ack": pt["ack"], "len": len(synack)}
    dg = build_udp(ip4_to_bytes("192.168.2.10"), ip4_to_bytes("192.168.2.25"), 17400, 55555, b"ping-amd")
    ans = rt.handle(CMD_UDP_ECHO, dg)
    pu = parse_udp(ans)
    out["udp_echo"] = {"hex": ans.hex(), "checksum_ok": pu["checksum_ok"], "ip_ok": pu["ip"]["checksum_ok"],
                       "payload": pu["payload"].decode(), "len": len(ans)}
    print(json.dumps(out))


if __name__ == "__main__":
    main()
