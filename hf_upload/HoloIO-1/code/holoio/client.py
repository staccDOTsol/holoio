"""HOLOIO transport client (bytes in / bytes out over real TCP or UDP sockets)."""
from __future__ import annotations

import argparse
import socket
import struct
import sys

from .protocol import MAGIC, CMD_NAMES


def cmd_id(name_or_int):
    if isinstance(name_or_int, int):
        return name_or_int
    rev = {v: k for k, v in CMD_NAMES.items()}
    if name_or_int in rev:
        return rev[name_or_int]
    return int(name_or_int, 0)


def udp_request(host: str, port: int, cmd, payload: bytes, timeout: float = 10.0):
    c = cmd_id(cmd)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    try:
        s.sendto(MAGIC + bytes([c]) + payload, (host, port))
        data, _ = s.recvfrom(65535)
    finally:
        s.close()
    if len(data) < 5 or data[:4] != MAGIC:
        raise RuntimeError("bad response magic")
    return data[4], data[5:]


def tcp_request(host: str, port: int, cmd, payload: bytes, timeout: float = 30.0):
    c = cmd_id(cmd)
    s = socket.create_connection((host, port), timeout=timeout)
    s.settimeout(timeout)
    try:
        s.sendall(MAGIC + bytes([c]) + len(payload).to_bytes(4, "big") + payload)
        hdr = b""
        while len(hdr) < 9:
            chunk = s.recv(9 - len(hdr))
            if not chunk:
                raise RuntimeError("connection closed in header")
            hdr += chunk
        if hdr[:4] != MAGIC:
            raise RuntimeError("bad response magic")
        status = hdr[4]
        ln = int.from_bytes(hdr[5:9], "big")
        body = b""
        while len(body) < ln:
            chunk = s.recv(min(65536, ln - len(body)))
            if not chunk:
                raise RuntimeError("connection closed in body")
            body += chunk
        return status, body
    finally:
        s.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("host")
    ap.add_argument("cmd")
    ap.add_argument("payload_hex", nargs="?", default="")
    ap.add_argument("--udp-port", type=int, default=17400)
    ap.add_argument("--tcp-port", type=int, default=17401)
    ap.add_argument("--tcp", action="store_true")
    args = ap.parse_args()
    payload = bytes.fromhex(args.payload_hex) if args.payload_hex else b""
    if args.tcp:
        st, body = tcp_request(args.host, args.tcp_port, args.cmd, payload)
    else:
        st, body = udp_request(args.host, args.udp_port, args.cmd, payload)
    print(f"status={st} len={len(body)}")
    print(body.hex())


if __name__ == "__main__":
    main()
