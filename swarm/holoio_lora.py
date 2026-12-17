"""Real MLX LoRA adapters on HOLOIO-1 (byte-native ByteLlama).

Freezes every base linear layer (q/k/v/o gate/up/down of all blocks, embeddings,
norms and LM head) and adds rank-r A/B adapters on selected block linears:

    y = base(x) + scale * (x @ A.T) @ B.T

A: (r, in_dims), B: (out_dims, r), scale = alpha / r.
B is zero-initialised, so a fresh adapter is exactly the base model.

Adapter files are safetensors containing only the trainable LoRA tensors plus
metadata (base hash, rank, alpha, target layers).
"""
from __future__ import annotations

import hashlib
import json
import os
import numpy as np
import mlx.core as mx
import mlx.nn as nn

from holoio.model import ByteLlama, load_checkpoint
from holoio.st import save_file, load_file, load_metadata

TARGET_NAMES = ("q_proj", "k_proj", "v_proj", "o_proj", "w_gate", "w_up", "w_down")
DEFAULT_TARGETS = TARGET_NAMES


class LoRALinear(nn.Module):
    """Frozen base linear + low-rank trainable delta (B @ A)."""

    def __init__(self, base: nn.Linear, r: int = 8, alpha: float | None = None,
                 seed: int | None = None):
        super().__init__()
        out_dims, in_dims = base.weight.shape
        self.in_dims = int(in_dims)
        self.out_dims = int(out_dims)
        self.r = int(r)
        self.alpha = float(alpha if alpha is not None else 2 * r)
        self.scale = self.alpha / self.r
        # Keep the base weight as a frozen parameter under the *same* name the
        # base model uses so base weights stay addressable and frozen.
        self.weight = base.weight
        if seed is not None:
            key = mx.random.key(int(seed) & 0xFFFFFFFF)
            a = mx.random.normal((self.r, self.in_dims), key=key) * (1.0 / (self.in_dims ** 0.5))
        else:
            a = mx.random.normal((self.r, self.in_dims)) * (1.0 / (self.in_dims ** 0.5))
        self.lora_a = a.astype(mx.float32)
        self.lora_b = mx.zeros((self.out_dims, self.r), dtype=mx.float32)

    def __call__(self, x):
        y = x @ self.weight.T
        delta = (x @ self.lora_a.T) @ self.lora_b.T
        return y + self.scale * delta

    def delta_weight(self):
        """B @ A, shape (out_dims, in_dims)."""
        return self.lora_b @ self.lora_a


def apply_lora(model: ByteLlama, r: int = 8, alpha: float | None = None,
               targets=DEFAULT_TARGETS, layers=None, seed: int = 0) -> ByteLlama:
    """Wrap selected block linears in LoRALinear and freeze everything else."""
    targets = tuple(targets)
    for name in targets:
        if name not in TARGET_NAMES:
            raise ValueError(f"unknown target {name!r}; expected subset of {TARGET_NAMES}")
    n_layers = len(model.blocks)
    layer_ids = list(range(n_layers)) if layers is None else list(layers)
    count = 0
    for li in layer_ids:
        blk = model.blocks[li]
        mods = {
            "q_proj": (blk.attn, "q_proj"),
            "k_proj": (blk.attn, "k_proj"),
            "v_proj": (blk.attn, "v_proj"),
            "o_proj": (blk.attn, "o_proj"),
            "w_gate": (blk, "w_gate"),
            "w_up": (blk, "w_up"),
            "w_down": (blk, "w_down"),
        }
        for name in targets:
            parent, attr = mods[name]
            lin = getattr(parent, attr)
            if not isinstance(lin, nn.Linear):
                raise TypeError(f"{attr} is not nn.Linear (already wrapped?)")
            wrapped = LoRALinear(lin, r=r, alpha=alpha, seed=seed + li * 31 + count + 1)
            setattr(parent, attr, wrapped)
            count += 1
    # Freeze all parameters, then re-enable only lora_a / lora_b.
    model.freeze()
    for _, module in _walk_modules(model):
        if isinstance(module, LoRALinear):
            module.unfreeze(keys=["lora_a", "lora_b"])
    mx.eval(model.parameters())
    return model


def _walk_modules(model, prefix=""):
    """Yield (path, module) for all nested modules (deterministic order)."""
    for key in sorted(model.keys()):
        val = getattr(model, key)
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(val, nn.Module):
            yield path, val
            yield from _walk_modules(val, path)
        elif isinstance(val, list):
            for i, item in enumerate(val):
                if isinstance(item, nn.Module):
                    ipath = f"{path}.{i}"
                    yield ipath, item
                    yield from _walk_modules(item, ipath)


def lora_tensors(model: ByteLlama) -> dict:
    """Return {name: np.float32 array} for exactly the adapter tensors."""
    out = {}
    for name, arr in nn.utils.tree_flatten(model.trainable_parameters()):
        a = np.array(arr.astype(mx.float32))
        out[name] = np.ascontiguousarray(a, dtype=np.float32)
    return out


def lora_param_count(model: ByteLlama) -> int:
    return sum(v.size for v in lora_tensors(model).values())


def save_adapter(path: str, model: ByteLlama, metadata: dict | None = None) -> str:
    """Write adapter-only safetensors; returns sha256 of the file."""
    tensors = lora_tensors(model)
    if not tensors:
        raise ValueError("model has no trainable LoRA tensors")
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    save_file(tensors, path, metadata=metadata or {})
    return sha256_file(path)


def _set_param(model: ByteLlama, dotted: str, value):
    """Assign a single parameter by its flattened dotted path."""
    parts = dotted.split(".")
    obj = model
    for i, part in enumerate(parts):
        nxt = int(part) if isinstance(obj, list) else part
        if i == len(parts) - 1:
            if isinstance(obj, list):
                obj[nxt] = value
            else:
                setattr(obj, nxt, value)
        else:
            obj = obj[nxt] if isinstance(obj, list) else getattr(obj, nxt)


def load_adapter_into(model: ByteLlama, path: str):
    """Load adapter-only tensors into an already LoRA-wrapped model, strictly."""
    tensors = load_file(path)
    expected = {k for k, _ in nn.utils.tree_flatten(model.trainable_parameters())}
    got = set(tensors.keys())
    missing = sorted(expected - got)
    extra = sorted(got - expected)
    if missing or extra:
        raise ValueError(f"adapter key mismatch: missing={missing[:4]} extra={extra[:4]}")
    for k, v in tensors.items():
        _set_param(model, k, mx.array(v.astype(np.float32)))
    mx.eval(model.parameters())
    return model


def load_adapter(path: str, base_path: str, r: int, alpha: float | None = None,
                 targets=DEFAULT_TARGETS, layers=None) -> tuple[ByteLlama, dict]:
    """Load base checkpoint, wrap with LoRA, load adapter tensors strictly."""
    model, _, _ = load_checkpoint(base_path)
    apply_lora(model, r=r, alpha=alpha, targets=targets, layers=layers)
    load_adapter_into(model, path)
    return model, load_metadata(path)


def base_weights_unchanged(model: ByteLlama, base_path: str) -> bool:
    """Verify all frozen base parameters still equal the checkpoint."""
    base, _, _ = load_checkpoint(base_path)
    ours = dict(nn.utils.tree_flatten(model.parameters()))
    theirs = dict(nn.utils.tree_flatten(base.parameters()))
    for k, v in theirs.items():
        if k not in ours:
            return False
        if float(mx.max(mx.abs(ours[k] - v))) != 0.0:
            return False
    return True


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fingerprint_layer(A: np.ndarray, B: np.ndarray) -> np.ndarray:
    """Arrow fingerprint (SPEC section 2) with explicit shapes.

    A: (r, in), B: (out, r). Returns top right singular vector of B @ A,
    shape (in,), computed via the small r x r QR reduction:

        B = Qb Rb, A.T = Qa Ra,  B A = Qb (Rb Ra.T) Qa.T
    """
    A = np.asarray(A, dtype=np.float64)
    B = np.asarray(B, dtype=np.float64)
    Qa, Ra = np.linalg.qr(A.T, mode="reduced")
    Qb, Rb = np.linalg.qr(B, mode="reduced")
    U, S, Vh = np.linalg.svd(Rb @ Ra.T, full_matrices=False)
    return Qa @ Vh[0]


def adapter_fingerprints(path: str) -> dict:
    """Arrow prototype per adapted layer + summary stats from an adapter file."""
    tensors = load_file(path)
    layers = sorted({k.rsplit(".", 1)[0] for k in tensors})
    protos = {}
    for layer in layers:
        A = tensors[f"{layer}.lora_a"]
        B = tensors[f"{layer}.lora_b"]
        protos[layer] = fingerprint_layer(A, B)
    # Input dims differ per linear type (w_down takes ff_dim=768; the rest 256),
    # so prototypes stay keyed per layer rather than stacked into one matrix.
    dims = sorted({int(v.shape[0]) for v in protos.values()})
    return {
        "n_layers": len(layers),
        "prototype_dims": dims,
        "prototypes": {k: v.astype(float).tolist() for k, v in protos.items()},
        "proto_arrays": protos,
        "delta_norms": {
            layer: float(np.linalg.norm(tensors[f"{layer}.lora_b"] @ tensors[f"{layer}.lora_a"]))
            for layer in layers
        },
    }


def fingerprint_similarity(fp_a: dict, fp_b: dict) -> dict:
    """Compare two adapters' per-layer Arrow prototypes (cosine similarities)."""
    layers = sorted(set(fp_a["proto_arrays"]) & set(fp_b["proto_arrays"]))
    if not layers:
        raise ValueError("no common layers to compare")
    cos = []
    for layer in layers:
        va = np.asarray(fp_a["proto_arrays"][layer], dtype=np.float64)
        vb = np.asarray(fp_b["proto_arrays"][layer], dtype=np.float64)
        if va.shape != vb.shape:
            raise ValueError(f"layer {layer} prototype shapes differ: {va.shape} vs {vb.shape}")
        c = abs(float(np.dot(va, vb))) / (np.linalg.norm(va) * np.linalg.norm(vb) + 1e-12)
        cos.append(c)
    return {
        "layers": layers,
        "abs_cosine_per_layer": [round(float(c), 6) for c in cos],
        "mean_abs_cosine": round(float(np.mean(cos)), 6),
        "max_abs_cosine": round(float(np.max(cos)), 6),
    }
