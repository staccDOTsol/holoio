"""Pure-NumPy inference backend for the HOLOIO byte transformer.

Needed on machines without MLX (Windows/AMD Radeon box). Mathematically mirrors
the MLX ByteLlama forward pass bit-for-bit up to float32 associativity; greedy
decodes must match the MLX backend byte-for-byte (checked by cluster parity
tests).
"""
from __future__ import annotations

import numpy as np

from .st import load_file, load_metadata
from .vocab import EOS, DEFAULT_CFG


def _rmsnorm(x, w, eps=1e-5):
    return x * (1.0 / np.sqrt(np.mean(x * x, axis=-1, keepdims=True) + eps)) * w


def _silu(x):
    return x / (1.0 + np.exp(-x))


def _softmax(x, axis=-1):
    m = np.max(x, axis=axis, keepdims=True)
    e = np.exp(x - m)
    return e / np.sum(e, axis=axis, keepdims=True)


def _apply_rope(x, base=10000.0):
    """x: [H, T, hd]; MLX `nn.RoPE(traditional=False)` rotates half-split pairs."""
    H, T, hd = x.shape
    half = hd // 2
    inv = base ** (-np.arange(0, hd, 2, dtype=np.float64) / hd)
    pos = np.arange(T, dtype=np.float64)[:, None]
    ang = pos * inv[None, :]
    c = np.cos(ang).astype(np.float32)[None, :, :]
    s = np.sin(ang).astype(np.float32)[None, :, :]
    x1 = x[..., :half]
    x2 = x[..., half:]
    return np.concatenate([x1 * c - x2 * s, x1 * s + x2 * c], axis=-1)


class NumpyByteLlama:
    def __init__(self, cfg: dict, tensors: dict):
        self.cfg = cfg
        self.t = {k: np.asarray(v, dtype=np.float32) for k, v in tensors.items()
                  if k in ("embed.weight", "final_norm.weight", "lm_head.weight") or k.startswith("blocks.")}
        self.V = cfg["vocab_size"]
        self.D = cfg["dim"]
        self.L = cfg["n_layers"]
        self.H = cfg["n_heads"]
        self.KV = cfg["n_kv_heads"]
        self.FF = cfg["ff_dim"]
        self.hd = self.D // self.H
        self.base = float(cfg.get("rope_base", 10000.0))
        self._mask = None

    def nparams(self):
        return int(sum(v.size for v in self.t.values()))

    def forward(self, ids: np.ndarray) -> np.ndarray:
        """ids: [T] int -> logits [T, V] float32."""
        x = ids.astype(np.int64)
        T = len(x)
        if self._mask is None or self._mask.shape[0] < T:
            self._mask = np.triu(np.full((max(T, 256), max(T, 256)), -1e9, dtype=np.float32), k=1)
        h = self.t["embed.weight"][x]  # [T,D]
        for i in range(self.L):
            p = f"blocks.{i}."
            hn = _rmsnorm(h, self.t[p + "attn_norm.weight"])
            q = hn @ self.t[p + "attn.q_proj.weight"].T
            k = hn @ self.t[p + "attn.k_proj.weight"].T
            v = hn @ self.t[p + "attn.v_proj.weight"].T
            q = q.reshape(T, self.H, self.hd).transpose(1, 0, 2)
            k = k.reshape(T, self.KV, self.hd).transpose(1, 0, 2)
            v = v.reshape(T, self.KV, self.hd).transpose(1, 0, 2)
            q = _apply_rope(q, self.base)
            k = _apply_rope(k, self.base)
            if self.KV != self.H:
                rep = self.H // self.KV
                k = np.repeat(k, rep, axis=0)
                v = np.repeat(v, rep, axis=0)
            scores = (q @ k.transpose(0, 2, 1)) / np.sqrt(self.hd)
            scores = scores + self._mask[:T, :T][None, :, :]
            w = _softmax(scores, axis=-1)
            out = w @ v  # [H,T,hd]
            out = out.transpose(1, 0, 2).reshape(T, self.D)
            h = h + out @ self.t[p + "attn.o_proj.weight"].T
            hn = _rmsnorm(h, self.t[p + "ff_norm.weight"])
            g = hn @ self.t[p + "w_gate.weight"].T
            u = hn @ self.t[p + "w_up.weight"].T
            f = _silu(g) * u
            h = h + f @ self.t[p + "w_down.weight"].T
        hn = _rmsnorm(h, self.t["final_norm.weight"])
        return hn @ self.t["lm_head.weight"].T

    def generate(self, prompt: list[int], max_new: int = 76, eos: int = EOS) -> bytes:
        ids = list(prompt)
        out = bytearray()
        for _ in range(max_new):
            logits = self.forward(np.array(ids, dtype=np.int64))
            nxt = int(np.argmax(logits[-1]))
            if nxt == eos:
                break
            out.append(nxt & 0xFF)
            ids.append(nxt)
        return bytes(out)

    @classmethod
    def from_checkpoint(cls, path: str):
        import json
        tensors = load_file(path)
        meta = load_metadata(path)
        cfg = json.loads(meta.get("config", "{}")) if meta.get("config") else DEFAULT_CFG
        return cls(cfg, tensors), meta
