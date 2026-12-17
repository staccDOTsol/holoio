"""PyTorch (CPU / DirectML) implementation of the HOLOIO byte Llama model.

Matches holoio/model.py (MLX): half-split RoPE (MLX traditional=False / NeoX),
RMSNorm eps 1e-5, SwiGLU, untied lm_head. Used to train/polish on the AMD
Radeon GPU via torch-directml (and for parity checks).
"""
from __future__ import annotations

import math
import torch
import torch.nn as nn
import torch.nn.functional as F


class RMSNorm(nn.Module):
    def __init__(self, dim, eps=1e-5):
        super().__init__()
        self.weight = nn.Parameter(torch.ones(dim))
        self.eps = eps

    def forward(self, x):
        return x * torch.rsqrt(x.pow(2).mean(-1, keepdim=True) + self.eps) * self.weight


def apply_rope(x, base=10000.0):
    # x: [B, H, T, hd]; half-split rotation like MLX nn.RoPE(traditional=False)
    B, H, T, hd = x.shape
    half = hd // 2
    inv = base ** (-torch.arange(0, hd, 2, dtype=torch.float64) / hd)
    pos = torch.arange(T, dtype=torch.float64)
    ang = pos[:, None] * inv[None, :]
    c = torch.cos(ang).float().to(x.device)[None, None, :, :]
    s = torch.sin(ang).float().to(x.device)[None, None, :, :]
    x1 = x[..., :half]
    x2 = x[..., half:]
    return torch.cat([x1 * c - x2 * s, x1 * s + x2 * c], dim=-1)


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

    def forward(self, x, mask):
        B, T, D = x.shape
        hd = self.head_dim
        q = self.q_proj(x).view(B, T, self.n_heads, hd).transpose(1, 2)
        k = self.k_proj(x).view(B, T, self.n_kv_heads, hd).transpose(1, 2)
        v = self.v_proj(x).view(B, T, self.n_kv_heads, hd).transpose(1, 2)
        q = apply_rope(q); k = apply_rope(k)
        if self.n_kv_heads != self.n_heads:
            rep = self.n_heads // self.n_kv_heads
            k = k.repeat_interleave(rep, dim=1)
            v = v.repeat_interleave(rep, dim=1)
        scores = (q @ k.transpose(-1, -2)) / math.sqrt(hd)
        scores = scores + mask[:T, :T].to(scores.dtype)
        w = F.softmax(scores, dim=-1)
        out = (w @ v).transpose(1, 2).contiguous().view(B, T, D)
        return self.o_proj(out)


class Block(nn.Module):
    def __init__(self, dim, n_heads, n_kv_heads, ff_dim):
        super().__init__()
        self.attn_norm = RMSNorm(dim)
        self.attn = Attention(dim, n_heads, n_kv_heads)
        self.ff_norm = RMSNorm(dim)
        self.w_gate = nn.Linear(dim, ff_dim, bias=False)
        self.w_up = nn.Linear(dim, ff_dim, bias=False)
        self.w_down = nn.Linear(ff_dim, dim, bias=False)

    def forward(self, x, mask):
        x = x + self.attn(self.attn_norm(x), mask)
        h = self.ff_norm(x)
        x = x + self.w_down(F.silu(self.w_gate(h)) * self.w_up(h))
        return x


class TorchByteLlama(nn.Module):
    def __init__(self, cfg):
        super().__init__()
        self.cfg = dict(cfg)
        V = cfg["vocab_size"]; D = cfg["dim"]
        self.embed = nn.Embedding(V, D)
        self.blocks = nn.ModuleList([Block(D, cfg["n_heads"], cfg["n_kv_heads"], cfg["ff_dim"])
                                     for _ in range(cfg["n_layers"])])
        self.final_norm = RMSNorm(D)
        self.lm_head = nn.Linear(D, V, bias=False)
        mask = torch.triu(torch.full((max(cfg.get("max_len", 256), 256),) * 2, -1e9), diagonal=1)
        self.register_buffer("mask", mask, persistent=False)

    def forward(self, ids):
        h = self.embed(ids)
        for blk in self.blocks:
            h = blk(h, self.mask)
        return self.lm_head(self.final_norm(h))

    def load_holoio_tensors(self, tensors: dict):
        sd = self.state_dict()
        missing = []
        for k, t in tensors.items():
            if k.startswith(("circ.", "holo.", "delta_ram.")):
                continue
            if k not in sd:
                missing.append(k); continue
            sd[k] = torch.from_numpy(t.astype("float32")).to(sd[k].device)
        self.load_state_dict(sd)
        return missing
