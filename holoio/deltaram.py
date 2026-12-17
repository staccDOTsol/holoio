"""In-weight DeltaRAM: Qwenputer-style exact key/value memory rows.

A matrix `delta_ram.weight` of shape [SLOTS, WIDTH] lives in the HOLOIO
checkpoint. Keys are one-hot vectors, values are byte rows stored as float32
integers (exact). Writes use the gated delta rule with beta=1 so one row is
overwritten without touching any other row; reads are one-hot matrix-vector
products q^T M (the query/unbind step). Framework-free NumPy runtime.
"""
from __future__ import annotations

import os
import numpy as np
from .st import load_file, load_metadata, save_file

RAM_SLOTS = 1024
RAM_WIDTH = 32


def make_ram_tensor(slots: int = RAM_SLOTS, width: int = RAM_WIDTH):
    return np.zeros((slots, width), dtype=np.float32)


def update_checkpoint_tensor(path: str, name: str, array: np.ndarray):
    """Rewrite one tensor in a safetensors checkpoint, preserving all others."""
    tensors = load_file(path)
    meta = load_metadata(path)
    tensors[name] = np.ascontiguousarray(array)
    tmp = path + ".tmp"
    save_file(tensors, tmp, metadata=meta)
    os.replace(tmp, path)


class DeltaRAM:
    def __init__(self, matrix: np.ndarray | None = None, slots: int = RAM_SLOTS, width: int = RAM_WIDTH):
        if matrix is None:
            matrix = make_ram_tensor(slots, width)
        self.M = np.ascontiguousarray(matrix.astype(np.float32))
        self.slots, self.width = self.M.shape

    @classmethod
    def from_tensors(cls, tensors: dict):
        if "delta_ram.weight" not in tensors:
            return cls()
        return cls(np.asarray(tensors["delta_ram.weight"]))

    def to_tensor(self) -> np.ndarray:
        return np.ascontiguousarray(self.M)

    def _onehot(self, key: int) -> np.ndarray:
        if not (0 <= int(key) < self.slots):
            raise KeyError(f"ram key out of range: {key}")
        q = np.zeros(self.slots, dtype=np.float32)
        q[int(key)] = 1.0
        return q

    def read(self, key: int) -> bytes:
        """One-hot query: out = q^T M (matrix-vector product over weight rows)."""
        q = self._onehot(key)
        out = q @ self.M
        return np.rint(out).clip(0, 255).astype(np.uint8).tobytes()

    def write(self, key: int, value: bytes) -> bytes:
        """Delta-rule write with beta=1: M <- M + k (v - k^T M)^T. Exact row replace."""
        if len(value) > self.width:
            raise ValueError(f"value length {len(value)} > width {self.width}")
        padded = value + b"\x00" * (self.width - len(value))
        k = self._onehot(key)
        v = np.frombuffer(padded, dtype=np.uint8).astype(np.float32)
        prev = (k @ self.M).copy()
        delta = v - prev
        self.M = self.M + np.outer(k, delta).astype(np.float32)
        return np.rint(prev).clip(0, 255).astype(np.uint8).tobytes()

    def persist(self, checkpoint_path: str):
        update_checkpoint_tensor(checkpoint_path, "delta_ram.weight", self.to_tensor())
