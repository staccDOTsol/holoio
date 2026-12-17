"""HOLOIO byte-native transformer (Llama-style, MLX).

Learned base: embeddings over 272 byte/control tokens, RoPE attention, SwiGLU FFN,
RMSNorm, untied LM head. No modality tokenizer, no external tools.
"""
from __future__ import annotations

import json
import math
import numpy as np
import mlx.core as mx
import mlx.nn as nn

from .vocab import DEFAULT_CFG




class Attention(nn.Module):
    def __init__(self, dim, n_heads, n_kv_heads):
        super().__init__()
        self.n_heads = n_heads
        self.n_kv_heads = n_kv_heads
        self.head_dim = dim // n_heads
        self.q_proj = nn.Linear(dim, n_heads * self.head_dim, bias=False)
        self.k_proj = nn.Linear(dim, n_kv_heads * self.head_dim, bias=False)
        self.v_proj = nn.Linear(dim, n_kv_heads * self.head_dim, bias=False)
        self.o_proj = nn.Linear(n_heads * self.head_dim, dim, bias=False)
        self.rope = nn.RoPE(self.head_dim, traditional=False, base=10000.0)

    def __call__(self, x, mask):
        B, T, D = x.shape
        hd = self.head_dim
        q = self.q_proj(x).reshape(B, T, self.n_heads, hd).transpose(0, 2, 1, 3)
        k = self.k_proj(x).reshape(B, T, self.n_kv_heads, hd).transpose(0, 2, 1, 3)
        v = self.v_proj(x).reshape(B, T, self.n_kv_heads, hd).transpose(0, 2, 1, 3)
        q = self.rope(q)
        k = self.rope(k)
        if self.n_kv_heads != self.n_heads:
            rep = self.n_heads // self.n_kv_heads
            k = mx.repeat(k, rep, axis=1)
            v = mx.repeat(v, rep, axis=1)
        out = mx.fast.scaled_dot_product_attention(
            q, k, v, scale=1.0 / math.sqrt(hd), mask=mask
        )
        out = out.transpose(0, 2, 1, 3).reshape(B, T, D)
        return self.o_proj(out)


class Block(nn.Module):
    def __init__(self, dim, n_heads, n_kv_heads, ff_dim):
        super().__init__()
        self.attn_norm = nn.RMSNorm(dim)
        self.attn = Attention(dim, n_heads, n_kv_heads)
        self.ff_norm = nn.RMSNorm(dim)
        self.w_gate = nn.Linear(dim, ff_dim, bias=False)
        self.w_up = nn.Linear(dim, ff_dim, bias=False)
        self.w_down = nn.Linear(ff_dim, dim, bias=False)

    def __call__(self, x, mask):
        x = x + self.attn(self.attn_norm(x), mask)
        h = self.ff_norm(x)
        x = x + self.w_down(nn.silu(self.w_gate(h)) * self.w_up(h))
        return x


class ByteLlama(nn.Module):
    def __init__(self, cfg=None):
        super().__init__()
        cfg = dict(DEFAULT_CFG, **(cfg or {}))
        self.cfg = cfg
        V = cfg["vocab_size"]
        D = cfg["dim"]
        self.embed = nn.Embedding(V, D)
        self.blocks = [
            Block(D, cfg["n_heads"], cfg["n_kv_heads"], cfg["ff_dim"])
            for _ in range(cfg["n_layers"])
        ]
        self.final_norm = nn.RMSNorm(D)
        self.lm_head = nn.Linear(D, V, bias=False)
        self._mask_cache = {}

    def mask_for(self, T):
        if T not in self._mask_cache:
            self._mask_cache[T] = mx.triu(
                mx.full((T, T), -1e9, dtype=mx.float32), k=1
            )
        return self._mask_cache[T]

    def __call__(self, x):
        T = x.shape[1]
        mask = self.mask_for(T)
        h = self.embed(x)
        for blk in self.blocks:
            h = blk(h, mask)
        return self.lm_head(self.final_norm(h))

    def nparams(self):
        return sum(p.size for _, p in nn.utils.tree_flatten(self.parameters()))


def save_checkpoint(path, model: ByteLlama, extras: dict | None = None, metadata: dict | None = None):
    """Save model + extra tensors (circuits/holo/DeltaRAM) to one safetensors file."""
    from .st import save_file
    tensors = {}
    for k, v in nn.utils.tree_flatten(model.parameters()):
        tensors[k] = np.array(v.astype(mx.float32))
    if extras:
        for k, v in extras.items():
            if isinstance(v, mx.array):
                v = np.array(v)
            tensors[k] = np.ascontiguousarray(v)
    meta = {"config": json.dumps(model.cfg), "format": "holoio-1"}
    if metadata:
        meta.update({str(k): str(v) for k, v in metadata.items()})
    save_file(tensors, path, metadata=meta)


def load_checkpoint(path):
    """Returns (model, all_tensors_dict, metadata)."""
    from .st import load_file, load_metadata
    tensors = load_file(path)
    meta = load_metadata(path)
    cfg = json.loads(meta.get("config", "{}")) if meta.get("config") else DEFAULT_CFG
    model = ByteLlama(cfg)
    param_keys = {k for k, _ in nn.utils.tree_flatten(model.parameters())}
    weights = [(k, mx.array(v.astype(np.float32))) for k, v in tensors.items() if k in param_keys]
    model.load_weights(weights, strict=True)
    mx.eval(model.parameters())
    return model, tensors, meta
