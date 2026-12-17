"""Holographic representation layer (leCore-inspired FHRR/VSA blobs).

Any object is bytes. Small objects (<= HOLO_SLOTS=64 bytes) are encoded as ONE
complex phasor hypervector (Fourier Holographic Reduced Representation):
    H = sum_i P_i (*) B[byte_i]      (bind = elementwise complex multiply)
and decoded exactly by unbinding with P_i and cleaning up against the byte
codebook B. Larger objects get a fixed-size n-dimensional blob descriptor:
    blob = (1/sqrt(chunks)) * sum_j Q_j (*) encode(chunk_j)
where Q_j are chunk-index phasors. The descriptor supports similarity search,
graceful degradation, and cross-modal retrieval on raw bytes.

All vectors (codebook B, slot keys P_i, chunk key Q) live in the model
checkpoint (`holo.*` tensors) and are loaded from there at runtime.
"""
from __future__ import annotations

import numpy as np

HOLO_DIM = 2048
HOLO_SLOTS = 64
HOLO_CHUNK = 64


def make_hologram_tensors(dim: int = HOLO_DIM, slots: int = HOLO_SLOTS, seed: int = 0x484F4C4F):
    rng = np.random.default_rng(seed)
    def phasors(shape):
        z = np.exp(2j * np.pi * rng.random(shape)).astype(np.complex64)
        return np.ascontiguousarray(z.real.astype(np.float32)), np.ascontiguousarray(z.imag.astype(np.float32))
    cb_re, cb_im = phasors((256, dim))
    pos_re, pos_im = phasors((slots, dim))
    ch_re, ch_im = phasors((dim,))
    return {
        "holo.codebook.re": cb_re, "holo.codebook.im": cb_im,
        "holo.pos.re": pos_re, "holo.pos.im": pos_im,
        "holo.chunk.re": ch_re, "holo.chunk.im": ch_im,
    }


class HoloCodec:
    def __init__(self, tensors: dict):
        self.codebook = (np.asarray(tensors["holo.codebook.re"]) + 1j * np.asarray(tensors["holo.codebook.im"])).astype(np.complex64)
        self.pos = (np.asarray(tensors["holo.pos.re"]) + 1j * np.asarray(tensors["holo.pos.im"])).astype(np.complex64)
        self.chunk_key = (np.asarray(tensors["holo.chunk.re"]) + 1j * np.asarray(tensors["holo.chunk.im"])).astype(np.complex64)
        self.dim = self.codebook.shape[1]
        self.slots = self.pos.shape[0]

    # -- exact small-object hologram --------------------------------------
    def encode_exact(self, data: bytes) -> np.ndarray:
        if len(data) > self.slots:
            raise ValueError(f"exact hologram holds <= {self.slots} bytes, got {len(data)}")
        H = np.zeros(self.dim, dtype=np.complex64)
        for i, b in enumerate(data):
            H += self.pos[i] * self.codebook[b]
        return H

    def decode_exact(self, H: np.ndarray, nbytes: int):
        out = bytearray()
        scores_min = 1.0
        for i in range(nbytes):
            v = H * np.conj(self.pos[i])
            scores = (np.conj(v) @ self.codebook.T).real / self.dim
            b = int(np.argmax(scores))
            out.append(b)
            scores_min = min(scores_min, float(scores[b]))
        return bytes(out), scores_min

    def roundtrip(self, data: bytes):
        H = self.encode_exact(data)
        rec, score = self.decode_exact(H, len(data))
        return rec, score, H

    # -- fixed-size blob descriptor for arbitrary-length objects ----------
    def encode_chunk_vec(self, chunk: bytes) -> np.ndarray:
        H = np.zeros(self.dim, dtype=np.complex64)
        for i, b in enumerate(chunk[: self.slots]):
            H += self.pos[i] * self.codebook[b]
        return H

    def descriptor(self, data: bytes) -> np.ndarray:
        n = max(1, (len(data) + HOLO_CHUNK - 1) // HOLO_CHUNK)
        H = np.zeros(self.dim, dtype=np.complex64)
        Q = self.chunk_key.copy()
        for j in range(n):
            chunk = data[j * HOLO_CHUNK:(j + 1) * HOLO_CHUNK]
            if j > 0:
                Q = Q * self.chunk_key
                Q = Q / np.maximum(np.abs(Q), 1e-9)
            H += Q * self.encode_chunk_vec(chunk)
        return H / np.sqrt(n)

    @staticmethod
    def cosine(H1: np.ndarray, H2: np.ndarray) -> float:
        # Conjugate-symmetric real inner product (FHRR similarity).
        num = float(np.real(np.vdot(H1, H2)))
        den = float(np.linalg.norm(H1) * np.linalg.norm(H2) + 1e-12)
        return num / den


class HoloStore:
    """Associative store of n-dimensional blobs with cosine cleanup."""

    def __init__(self, codec: HoloCodec):
        self.codec = codec
        self.ids = []
        self.blobs = []
        self.raws = []

    def add(self, key: str, data: bytes):
        self.ids.append(key)
        self.blobs.append(self.codec.descriptor(data))
        self.raws.append(data)

    def query_vec(self, H: np.ndarray):
        best_i, best_s = -1, -2.0
        for i, b in enumerate(self.blobs):
            s = self.codec.cosine(H, b)
            if s > best_s:
                best_s, best_i = s, i
        return (self.ids[best_i], best_s) if best_i >= 0 else (None, -1.0)

    def query(self, probe: bytes):
        return self.query_vec(self.codec.descriptor(probe))
