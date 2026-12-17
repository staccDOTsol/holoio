"""Universal byte envelope: arbitrary object -> bytes -> HIOB blob.

No modality parsers: text, images, audio, video, executables, packet captures
are all just length-delimited raw bytes. Optional `kind` byte is a one-byte
hint (0=opaque, 1=text, 2=image, 3=audio, 4=video, 5=model/weights...).
"""
from __future__ import annotations

import struct

BLOB_MAGIC = b"HIOB"
BLOB_VERSION = 1
HEADER_LEN = 13  # magic(4)+ver(1)+kind(1)+len(8? no 4)+... defined below


def crc32_ieee(data: bytes) -> int:
    """Pure-Python CRC-32 (IEEE 802.3), no zlib import."""
    crc = 0xFFFFFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ (0xEDB88320 if (crc & 1) else 0)
    return crc ^ 0xFFFFFFFF


def wrap_blob(kind: int, raw: bytes) -> bytes:
    """Envelope raw bytes: HIOB | ver(1) | kind(1) | len(4 BE) | raw | crc32(4 BE)."""
    if not (0 <= kind <= 255):
        raise ValueError("kind must be one byte")
    head = BLOB_MAGIC + bytes([BLOB_VERSION, kind]) + len(raw).to_bytes(4, "big")
    body = head + raw
    return body + crc32_ieee(body).to_bytes(4, "big")


def parse_blob(blob: bytes):
    if len(blob) < 15 or blob[:4] != BLOB_MAGIC:
        raise ValueError("not a HIOB blob")
    ver, kind = blob[4], blob[5]
    if ver != BLOB_VERSION:
        raise ValueError("bad HIOB version")
    n = int.from_bytes(blob[6:10], "big")
    raw = blob[10:10 + n]
    crc = int.from_bytes(blob[10 + n:14 + n], "big")
    if len(raw) != n or len(blob) != 14 + n:
        raise ValueError("bad HIOB length")
    if crc != crc32_ieee(blob[:10 + n]):
        raise ValueError("bad HIOB crc32")
    return kind, raw
