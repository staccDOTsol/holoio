"""Portable safetensors reader/writer.

Uses the `safetensors` package when installed; otherwise a pure-Python/NumPy
implementation of the safetensors format (needed on the Windows/AMD box which
has no safetensors wheel installed).
"""
from __future__ import annotations

import json
import os
import struct
import numpy as np

try:  # pragma: no cover - depends on environment
    from safetensors.numpy import load_file as _st_load_file, save_file as _st_save_file
    from safetensors import safe_open as _st_safe_open
    HAS_SAFETENSORS = True
except Exception:  # pragma: no cover
    HAS_SAFETENSORS = False

_DTYPE_FROM_ST = {
    "F32": np.float32, "F64": np.float64, "F16": np.float16,
    "U8": np.uint8, "U16": np.uint16, "U32": np.uint32, "U64": np.uint64,
    "I8": np.int8, "I16": np.int16, "I32": np.int32, "I64": np.int64,
    "BOOL": np.bool_,
}
_DTYPE_TO_ST = {np.dtype(v): k for k, v in _DTYPE_FROM_ST.items()}


def _read_header(path: str):
    with open(path, "rb") as f:
        raw = f.read(8)
        if len(raw) != 8:
            raise ValueError("short safetensors file")
        n = struct.unpack("<Q", raw)[0]
        header = json.loads(f.read(n).decode("utf-8"))
        data_start = 8 + n
    return header, data_start


def load_metadata(path: str) -> dict:
    if HAS_SAFETENSORS:
        with _st_safe_open(path, framework="numpy") as f:
            return dict(f.metadata() or {})
    header, _ = _read_header(path)
    return dict(header.get("__metadata__", {}))


def load_file(path: str) -> dict:
    if HAS_SAFETENSORS:
        return dict(_st_load_file(path))
    header, data_start = _read_header(path)
    out = {}
    with open(path, "rb") as f:
        f.seek(data_start)
        blob = f.read()
    for name, info in header.items():
        if name == "__metadata__":
            continue
        dt = _DTYPE_FROM_ST.get(info["dtype"])
        if dt is None:
            raise ValueError(f"unsupported dtype {info['dtype']}")
        begin, end = info["data_offsets"]
        arr = np.frombuffer(blob[begin:end], dtype=np.dtype(dt).newbyteorder("<"))
        out[name] = arr.reshape(info["shape"]).copy()
    return out


def save_file(tensors: dict, path: str, metadata: dict | None = None):
    if HAS_SAFETENSORS:
        _st_save_file(tensors, path, metadata=({k: str(v) for k, v in metadata.items()} if metadata else None))
        return
    header = {}
    if metadata:
        header["__metadata__"] = {str(k): str(v) for k, v in metadata.items()}
    blobs = []
    offset = 0
    for name in sorted(tensors.keys()):
        arr = np.ascontiguousarray(tensors[name])
        if arr.dtype.byteorder == ">":
            arr = arr.astype(arr.dtype.newbyteorder("<"))
        key = _DTYPE_TO_ST.get(arr.dtype)
        if key is None:
            raise ValueError(f"unsupported dtype {arr.dtype} for {name}")
        raw = arr.astype(arr.dtype.newbyteorder("<"), copy=False).tobytes()
        header[name] = {"dtype": key, "shape": list(arr.shape), "data_offsets": [offset, offset + len(raw)]}
        blobs.append(raw)
        offset += len(raw)
    hbytes = json.dumps(header, separators=(",", ":")).encode("utf-8")
    pad = (-len(hbytes)) % 8
    hbytes += b" " * pad
    with open(path, "wb") as f:
        f.write(struct.pack("<Q", len(hbytes)))
        f.write(hbytes)
        for b in blobs:
            f.write(b)
