"""Compiled in-weight circuits for HOLOIO (qwenputer-style fixed-weight organs).

Pure Python/NumPy arithmetic. NO imports of hashlib, hmac, base64, ipaddress,
socket, cryptography, nacl or any external protocol/crypto library are used in
this module. All standard constants are read from `circ.*` tensors that live in
the HOLOIO safetensors checkpoint, so corrupting the checkpoint corrupts the
circuit (demonstrated by ablation tests).
"""
from __future__ import annotations

import numpy as np


class CircuitBank:
    """Fixed-weight circuit constants loaded from the model checkpoint."""

    def __init__(self, tensors: dict):
        def get(name):
            if name not in tensors:
                raise KeyError(f"missing circuit tensor {name}")
            return np.asarray(tensors[name])

        self.sha256_h0 = [int(x) for x in get("circ.sha256.h0")]
        self.sha256_k = [int(x) for x in get("circ.sha256.k")]
        self.sha512_h0 = [int(x) for x in get("circ.sha512.h0")]
        self.sha512_k = [int(x) for x in get("circ.sha512.k")]
        self.sha1_h0 = [int(x) for x in get("circ.sha1.h0")]
        self.sha1_k = [int(x) for x in get("circ.sha1.k")]
        self.sha3_rc = [int(x) for x in get("circ.sha3.rc")]
        self.sha3_rot = get("circ.sha3.rot").tolist()
        self.base32_alphabet = bytes(int(x) for x in get("circ.base32.alphabet"))
        self.tor_version = bytes(int(x) for x in get("circ.tor.v3_version"))
        self.tor_checksum_prefix = bytes(int(x) for x in get("circ.tor.checksum_prefix"))
        self.tor_secret_prefix = bytes(int(x) for x in get("circ.tor.secret_prefix"))
        self.tor_public_prefix = bytes(int(x) for x in get("circ.tor.public_prefix"))
        self.tracker_prefix = bytes(int(x) for x in get("circ.bencode.tracker_prefix"))
        ep = bytes(int(x) for x in get("circ.ed25519.params"))
        self.ed_p = int.from_bytes(ep[0:32], "little")
        self.ed_d = int.from_bytes(ep[32:64], "little")
        self.ed_bx = int.from_bytes(ep[64:96], "little")
        self.ed_by = int.from_bytes(ep[96:128], "little")
        self.ed_l = int.from_bytes(ep[128:160], "little")


# ---------------------------------------------------------------------------
# FIPS 180-4 hash circuits
# ---------------------------------------------------------------------------
def _rotr(x, n, bits):
    return ((x >> n) | (x << (bits - n))) & ((1 << bits) - 1)


def sha256(cb: CircuitBank, msg: bytes) -> bytes:
    K, H = cb.sha256_k, list(cb.sha256_h0)
    ml = len(msg) * 8
    data = msg + b"\x80" + b"\x00" * ((55 - len(msg)) % 64) + ml.to_bytes(8, "big")
    mask = 0xFFFFFFFF
    for off in range(0, len(data), 64):
        w = [int.from_bytes(data[off + 4 * i: off + 4 * i + 4], "big") for i in range(16)]
        for i in range(16, 64):
            s0 = _rotr(w[i - 15], 7, 32) ^ _rotr(w[i - 15], 18, 32) ^ (w[i - 15] >> 3)
            s1 = _rotr(w[i - 2], 17, 32) ^ _rotr(w[i - 2], 19, 32) ^ (w[i - 2] >> 10)
            w.append((w[i - 16] + s0 + w[i - 7] + s1) & mask)
        a, b, c, d, e, f, g, h = H
        for i in range(64):
            S1 = _rotr(e, 6, 32) ^ _rotr(e, 11, 32) ^ _rotr(e, 25, 32)
            ch = (e & f) ^ ((~e & mask) & g)
            t1 = (h + S1 + ch + K[i] + w[i]) & mask
            S0 = _rotr(a, 2, 32) ^ _rotr(a, 13, 32) ^ _rotr(a, 22, 32)
            maj = (a & b) ^ (a & c) ^ (b & c)
            t2 = (S0 + maj) & mask
            h, g, f, e, d, c, b, a = g, f, e, (d + t1) & mask, c, b, a, (t1 + t2) & mask
        H = [(x + y) & mask for x, y in zip(H, [a, b, c, d, e, f, g, h])]
    return b"".join(x.to_bytes(4, "big") for x in H)


def sha512(cb: CircuitBank, msg: bytes) -> bytes:
    K, H = cb.sha512_k, list(cb.sha512_h0)
    ml = len(msg) * 8
    data = msg + b"\x80" + b"\x00" * ((111 - len(msg)) % 128) + ml.to_bytes(16, "big")
    mask = (1 << 64) - 1
    for off in range(0, len(data), 128):
        w = [int.from_bytes(data[off + 8 * i: off + 8 * i + 8], "big") for i in range(16)]
        for i in range(16, 80):
            s0 = _rotr(w[i - 15], 1, 64) ^ _rotr(w[i - 15], 8, 64) ^ (w[i - 15] >> 7)
            s1 = _rotr(w[i - 2], 19, 64) ^ _rotr(w[i - 2], 61, 64) ^ (w[i - 2] >> 6)
            w.append((w[i - 16] + s0 + w[i - 7] + s1) & mask)
        a, b, c, d, e, f, g, h = H
        for i in range(80):
            S1 = _rotr(e, 14, 64) ^ _rotr(e, 18, 64) ^ _rotr(e, 41, 64)
            ch = (e & f) ^ ((~e & mask) & g)
            t1 = (h + S1 + ch + K[i] + w[i]) & mask
            S0 = _rotr(a, 28, 64) ^ _rotr(a, 34, 64) ^ _rotr(a, 39, 64)
            maj = (a & b) ^ (a & c) ^ (b & c)
            t2 = (S0 + maj) & mask
            h, g, f, e, d, c, b, a = g, f, e, (d + t1) & mask, c, b, a, (t1 + t2) & mask
        H = [(x + y) & mask for x, y in zip(H, [a, b, c, d, e, f, g, h])]
    return b"".join(x.to_bytes(8, "big") for x in H)


def sha1(cb: CircuitBank, msg: bytes) -> bytes:
    H = list(cb.sha1_h0)
    K = cb.sha1_k
    ml = len(msg) * 8
    data = msg + b"\x80" + b"\x00" * ((55 - len(msg)) % 64) + ml.to_bytes(8, "big")
    mask = 0xFFFFFFFF
    for off in range(0, len(data), 64):
        w = [int.from_bytes(data[off + 4 * i: off + 4 * i + 4], "big") for i in range(16)]
        for i in range(16, 80):
            w.append(_rol32(w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16], 1))
        a, b, c, d, e = H
        for i in range(80):
            if i < 20:
                f = (b & c) | ((~b & mask) & d); k = K[0]
            elif i < 40:
                f = b ^ c ^ d; k = K[1]
            elif i < 60:
                f = (b & c) | (b & d) | (c & d); k = K[2]
            else:
                f = b ^ c ^ d; k = K[3]
            temp = (_rol32(a, 5) + f + e + k + w[i]) & mask
            e, d, c, b, a = d, c, _rol32(b, 30), a, temp
        H = [(x + y) & mask for x, y in zip(H, [a, b, c, d, e])]
    return b"".join(x.to_bytes(4, "big") for x in H)


def _rol32(x, n):
    return ((x << n) | (x >> (32 - n))) & 0xFFFFFFFF


def _keccak_f1600(cb: CircuitBank, state):
    mask = (1 << 64) - 1
    rot = cb.sha3_rot
    for rc in cb.sha3_rc:
        # theta
        C = [state[x] ^ state[x + 5] ^ state[x + 10] ^ state[x + 15] ^ state[x + 20] for x in range(5)]
        D = [C[(x - 1) % 5] ^ _rol64(C[(x + 1) % 5], 1) for x in range(5)]
        for x in range(5):
            for y in range(5):
                state[x + 5 * y] ^= D[x]
        # rho + pi
        B = [0] * 25
        for x in range(5):
            for y in range(5):
                v = state[x + 5 * y]
                r = rot[x][y]
                if r:
                    v = _rol64(v, r)
                B[y + 5 * ((2 * x + 3 * y) % 5)] = v
        # chi
        for x in range(5):
            for y in range(5):
                state[x + 5 * y] = B[x + 5 * y] ^ ((~B[(x + 1) % 5 + 5 * y] & mask) & B[(x + 2) % 5 + 5 * y])
        # iota
        state[0] ^= rc
    return state


def _rol64(x, n):
    return ((x << n) | (x >> (64 - n))) & 0xFFFFFFFFFFFFFFFF


def sha3_256(cb: CircuitBank, msg: bytes) -> bytes:
    rate = 136
    state = [0] * 25
    padded = bytearray(msg)
    padded.append(0x06)
    while len(padded) % rate != 0:
        padded.append(0)
    padded[-1] |= 0x80
    for off in range(0, len(padded), rate):
        block = padded[off:off + rate]
        for i in range(rate // 8):
            state[i] ^= int.from_bytes(block[8 * i: 8 * i + 8], "little")
        _keccak_f1600(cb, state)
    out = b"".join(state[i].to_bytes(8, "little") for i in range(4))
    return out[:32]


# ---------------------------------------------------------------------------
# Base32 / Tor v3 / Ed25519
# ---------------------------------------------------------------------------
def base32_encode(cb: CircuitBank, data: bytes) -> bytes:
    alpha = cb.base32_alphabet
    out = bytearray()
    buf = 0
    bits = 0
    for b in data:
        buf = (buf << 8) | b
        bits += 8
        while bits >= 5:
            bits -= 5
            out.append(alpha[(buf >> bits) & 31])
    if bits > 0:
        out.append(alpha[(buf << (5 - bits)) & 31])
    return bytes(out)


def _ed_inv(x, p):
    return pow(x, p - 2, p)


def _ed_add(cb: CircuitBank, P, Q):
    p, d = cb.ed_p, cb.ed_d
    x1, y1, z1, t1 = P
    x2, y2, z2, t2 = Q
    a = (y1 - x1) * (y2 - x2) % p
    b = (y1 + x1) * (y2 + x2) % p
    c = t1 * 2 * d * t2 % p
    dd = z1 * 2 * z2 % p
    e = (b - a) % p
    f = (dd - c) % p
    g = (dd + c) % p
    h = (b + a) % p
    return (e * f % p, g * h % p, f * g % p, e * h % p)


def _ed_mul(cb: CircuitBank, s, P):
    p = cb.ed_p
    R = (0, 1, 1, 0)
    Q = P
    while s > 0:
        if s & 1:
            R = _ed_add(cb, R, Q)
        Q = _ed_add(cb, Q, Q)
        s >>= 1
    return R


def _ed_encode(cb: CircuitBank, P) -> bytes:
    p = cb.ed_p
    x, y, z, _ = P
    zi = _ed_inv(z, p)
    x = x * zi % p
    y = y * zi % p
    enc = bytearray(y.to_bytes(32, "little"))
    if x & 1:
        enc[31] |= 0x80
    return bytes(enc)


def _clamp(h32: bytearray):
    h32[0] &= 248
    h32[31] &= 127
    h32[31] |= 64
    return h32


def ed25519_expand(cb: CircuitBank, seed: bytes) -> bytes:
    h = bytearray(sha512(cb, seed))
    a = _clamp(bytearray(h[:32]))
    return bytes(a) + bytes(h[32:])


def ed25519_pubkey_from_expanded(cb: CircuitBank, expanded: bytes) -> bytes:
    p = cb.ed_p
    a = int.from_bytes(expanded[:32], "little")
    B = (cb.ed_bx, cb.ed_by, 1, cb.ed_bx * cb.ed_by % p)
    return _ed_encode(cb, _ed_mul(cb, a, B))


def ed25519_pubkey(cb: CircuitBank, seed: bytes) -> bytes:
    return ed25519_pubkey_from_expanded(cb, ed25519_expand(cb, seed))


def tor_v3_onion_from_pubkey(cb: CircuitBank, pubkey: bytes) -> bytes:
    vers = cb.tor_version
    chk = sha3_256(cb, cb.tor_checksum_prefix + pubkey + vers)[:2]
    return base32_encode(cb, pubkey + chk + vers) + b".onion"


def tor_v3_identity(cb: CircuitBank, seed: bytes) -> dict:
    """Derive a full Tor v3 onion-service identity in-weight."""
    expanded = ed25519_expand(cb, seed)
    pub = ed25519_pubkey_from_expanded(cb, expanded)
    hostname = tor_v3_onion_from_pubkey(cb, pub)
    return {
        "hostname": hostname,
        "pubkey": pub,
        "expanded": expanded,
        "secret_file": cb.tor_secret_prefix + expanded,
        "public_file": cb.tor_public_prefix + pub,
    }


# ---------------------------------------------------------------------------
# RFC 1071 internet checksum
# ---------------------------------------------------------------------------
def internet_checksum(data: bytes) -> int:
    if len(data) % 2:
        data = data + b"\x00"
    s = 0
    for i in range(0, len(data), 2):
        s += (data[i] << 8) | data[i + 1]
        s = (s & 0xFFFF) + (s >> 16)
    return (~s) & 0xFFFF
