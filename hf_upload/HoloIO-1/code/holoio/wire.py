"""Raw wire-format protocol circuits for HOLOIO: IPv4 / TCP / UDP.

Pure byte arithmetic using the in-weight internet checksum circuit. No socket,
scapy, dpkt, or external protocol libraries. Used by the runtime to consume and
produce real on-wire packets as bytes.
"""
from __future__ import annotations

from .circuits import internet_checksum

TCP_FIN = 0x01
TCP_SYN = 0x02
TCP_RST = 0x04
TCP_PSH = 0x08
TCP_ACK = 0x10
TCP_URG = 0x20


def ip4_to_bytes(s: str) -> bytes:
    parts = s.split(".")
    if len(parts) != 4:
        raise ValueError("bad IPv4")
    return bytes(int(p) & 0xFF for p in parts)


def bytes_to_ip4(b: bytes) -> str:
    return ".".join(str(x) for x in b)


def build_ipv4(src: bytes, dst: bytes, proto: int, payload: bytes,
               ident: int = 0x484F, ttl: int = 64, flags_frag: int = 0x4000,
               ihl: int = 5, options: bytes = b"", tos: int = 0) -> bytes:
    total_len = (ihl + len(options) // 4) * 4 + len(payload)
    hdr = bytearray(20)
    hdr[0] = (4 << 4) | (ihl + len(options) // 4)
    hdr[1] = tos
    hdr[2:4] = total_len.to_bytes(2, "big")
    hdr[4:6] = (ident & 0xFFFF).to_bytes(2, "big")
    hdr[6:8] = (flags_frag & 0xFFFF).to_bytes(2, "big")
    hdr[8] = ttl
    hdr[9] = proto
    hdr[10:12] = b"\x00\x00"
    hdr[12:16] = src
    hdr[16:20] = dst
    hdr += options
    cs = internet_checksum(bytes(hdr))
    hdr[10:12] = cs.to_bytes(2, "big")
    return bytes(hdr) + payload


def parse_ipv4(pkt: bytes) -> dict:
    if len(pkt) < 20:
        raise ValueError("short ipv4")
    ver = pkt[0] >> 4
    ihl = (pkt[0] & 0x0F) * 4
    total = int.from_bytes(pkt[2:4], "big")
    return {
        "version": ver,
        "ihl": ihl,
        "total_len": total,
        "ident": int.from_bytes(pkt[4:6], "big"),
        "flags_frag": int.from_bytes(pkt[6:8], "big"),
        "ttl": pkt[8],
        "proto": pkt[9],
        "checksum": int.from_bytes(pkt[10:12], "big"),
        "checksum_ok": internet_checksum(pkt[:ihl]) == 0,
        "src": pkt[12:16],
        "dst": pkt[16:20],
        "options": pkt[20:ihl],
        "payload": pkt[ihl:total],
        "trailing": pkt[total:],
        "len_ok": total == len(pkt),
    }


def _pseudo_header(src: bytes, dst: bytes, proto: int, length: int) -> bytes:
    return src + dst + b"\x00" + bytes([proto]) + length.to_bytes(2, "big")


def build_tcp(src: bytes, dst: bytes, sport: int, dport: int, seq: int, ack: int,
              flags: int, window: int = 65535, payload: bytes = b"",
              options: bytes = b"", urg: int = 0) -> bytes:
    if len(options) % 4:
        options += b"\x00" * (4 - len(options) % 4)
    doff = 5 + len(options) // 4
    hdr = bytearray(20)
    hdr[0:2] = (sport & 0xFFFF).to_bytes(2, "big")
    hdr[2:4] = (dport & 0xFFFF).to_bytes(2, "big")
    hdr[4:8] = (seq & 0xFFFFFFFF).to_bytes(4, "big")
    hdr[8:12] = (ack & 0xFFFFFFFF).to_bytes(4, "big")
    hdr[12] = (doff << 4)
    hdr[13] = flags & 0xFF
    hdr[14:16] = (window & 0xFFFF).to_bytes(2, "big")
    hdr[16:18] = b"\x00\x00"
    hdr[18:20] = (urg & 0xFFFF).to_bytes(2, "big")
    hdr += options
    tcp_len = len(hdr) + len(payload)
    cs = internet_checksum(_pseudo_header(src, dst, 6, tcp_len) + bytes(hdr) + payload)
    hdr[16:18] = cs.to_bytes(2, "big")
    return bytes(hdr) + payload


def parse_tcp(pkt: bytes) -> dict:
    ip = parse_ipv4(pkt)
    seg = ip["payload"]
    if len(seg) < 20:
        raise ValueError("short tcp")
    doff = (seg[12] >> 4) * 4
    length = len(seg)
    cs_ok = internet_checksum(_pseudo_header(ip["src"], ip["dst"], 6, length) + seg) == 0
    return {
        "ip": ip,
        "sport": int.from_bytes(seg[0:2], "big"),
        "dport": int.from_bytes(seg[2:4], "big"),
        "seq": int.from_bytes(seg[4:8], "big"),
        "ack": int.from_bytes(seg[8:12], "big"),
        "doff": doff,
        "flags": seg[13],
        "window": int.from_bytes(seg[14:16], "big"),
        "checksum": int.from_bytes(seg[16:18], "big"),
        "checksum_ok": cs_ok,
        "options": seg[20:doff],
        "payload": seg[doff:],
    }


def tcp_synack_from_syn(syn_packet: bytes, server_isn: int, window: int = 65535,
                        options: bytes = b"") -> bytes:
    """Consume a raw IPv4+TCP SYN packet (bytes) and emit the SYN-ACK packet bytes."""
    t = parse_tcp(syn_packet)
    if not (t["flags"] & TCP_SYN):
        raise ValueError("not a SYN packet")
    if not t["ip"]["checksum_ok"]:
        raise ValueError("bad IPv4 checksum on SYN")
    if not t["checksum_ok"]:
        raise ValueError("bad TCP checksum on SYN")
    src = t["ip"]["dst"]
    dst = t["ip"]["src"]
    seg = build_tcp(
        src, dst,
        sport=t["dport"], dport=t["sport"],
        seq=server_isn & 0xFFFFFFFF,
        ack=(t["seq"] + 1) & 0xFFFFFFFF,
        flags=TCP_SYN | TCP_ACK, window=window, options=options,
    )
    return build_ipv4(src, dst, 6, seg, ident=t["ip"]["ident"] + 1)


def build_udp(src: bytes, dst: bytes, sport: int, dport: int, payload: bytes) -> bytes:
    length = 8 + len(payload)
    hdr = bytearray(8)
    hdr[0:2] = (sport & 0xFFFF).to_bytes(2, "big")
    hdr[2:4] = (dport & 0xFFFF).to_bytes(2, "big")
    hdr[4:6] = length.to_bytes(2, "big")
    hdr[6:8] = b"\x00\x00"
    cs = internet_checksum(_pseudo_header(src, dst, 17, length) + bytes(hdr) + payload)
    if cs == 0:
        cs = 0xFFFF
    hdr[6:8] = cs.to_bytes(2, "big")
    return build_ipv4(src, dst, 17, bytes(hdr) + payload)


def parse_udp(pkt: bytes) -> dict:
    ip = parse_ipv4(pkt)
    dat = ip["payload"]
    if len(dat) < 8:
        raise ValueError("short udp")
    length = int.from_bytes(dat[4:6], "big")
    cs = int.from_bytes(dat[6:8], "big")
    cs_ok = True
    if cs != 0:
        cs_ok = internet_checksum(_pseudo_header(ip["src"], ip["dst"], 17, length) + dat[:length]) == 0
    return {
        "ip": ip,
        "sport": int.from_bytes(dat[0:2], "big"),
        "dport": int.from_bytes(dat[2:4], "big"),
        "length": length,
        "length_ok": length == len(dat),
        "checksum": cs,
        "checksum_ok": cs_ok,
        "payload": dat[8:length],
    }


def udp_echo_wire(datagram: bytes) -> bytes:
    """Consume a raw IPv4+UDP datagram and emit the echoed IPv4+UDP datagram."""
    u = parse_udp(datagram)
    if not u["ip"]["checksum_ok"]:
        raise ValueError("bad IPv4 checksum on UDP datagram")
    if not u["checksum_ok"]:
        raise ValueError("bad UDP checksum on datagram")
    return build_udp(u["ip"]["dst"], u["ip"]["src"], u["dport"], u["sport"], u["payload"])
