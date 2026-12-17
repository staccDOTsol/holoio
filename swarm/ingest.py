"""HoloIO Swarm ingestion: one artifact in -> one gated expert out.

Implements SPEC v0.3 sections 1 (Specialist lane), 3 (Ingestion) and the
ingestion-facing parts of 6 (manifest signing, promotion, trust bootstrap).

Stages (each recorded as a stage event on the job):

    validate -> verify -> train -> eval -> fingerprint -> manifest -> serve

Accepted artifacts
------------------
* ``*.jsonl``            rows ``{prompt, completion, verification?, ...}`` with an
                         opt-in meta row (or an explicit ``opt_in=True`` argument).
* signed capture slice   single JSON object ``{kind: "capture_slice", ...}`` with a
                         mock Ed25519 signature over canonical JSON.
* LoRA file              ``*.npz`` or ``*.json`` with ``A`` [r, d], ``B`` [V, r],
                         ``alpha`` and a ``base_hash`` in metadata.
* full fine-tune diff    ``*.npz`` or ``*.json`` with a ``diff`` / ``W_new`` matrix
                         ``[V, d]``; a rank-r SVD produces the LoRA adapter.

Rejected hard (raises before any training):
* quantized artifacts (GGUF magic, quant filenames, ``quantized: true`` metadata,
  weight bits < 16)
* base_hash mismatch between the artifact and ``--base`` (or a row-level hash)

The tiny numpy "byte LM" used for the training/eval demo is deterministic in the
base hash: a 272-token vocab (256 bytes + 16 control tokens), mean+last-token
context embedding (d=48) and a LoRA-adapted LM head W [272, 48].  It is a real
gradient-trained low-rank adapter, not a canned result; its absolute quality as an
LM is intentionally tiny (the base weights are a deterministic random init).
"""

from __future__ import annotations

import copy
import hashlib
import importlib
import json
import math
import os
import re
import struct
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SWARM_HOME_ENV = "HOLO_SWARM_HOME"
DEFAULT_HOME_DIRNAME = ".holo_swarm"

MANIFEST_SCHEMA = "holoio.swarm.manifest/0.3"
REGISTRY_SCHEMA = "holoio.swarm.registry/1"
CAPTURE_SCHEMA = "holoio.swarm.capture_slice/1"

VOCAB_SIZE = 272
D_MODEL = 48
# Byte vocabulary control tokens (mirrors holoio.vocab; kept local so the swarm
# package does not depend on the training repo layout).
SEP = 258
EOS = 257

#: Deterministic demo base identifier.  The tiny LM weights are seeded from this
#: string, so `--base` is a real pin on the base weights within this demo.
DEMO_BASE_HASH = hashlib.sha256(b"holoio-tiny-byte-lm:v1:V272:D48").hexdigest()

LORA_DEFAULTS = {
    "rank": 4,
    "alpha": None,  # defaults to rank (scale = 1.0)
    "steps": 25,
    "lr": 0.004,
    "weight_decay": 0.0,
    "seed": 7,
}

MAX_DRIFT = 0.02  # 2 % absolute relative drift budget (SPEC §3 stage 4)

DRIFT_METHOD_NOTE = (
    "drift = abs(after-before)/before on the pool reference probes and canaries; "
    "gate is faithful to the <2% SPEC budget"
)

# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class IngestError(Exception):
    """Base class for all ingestion rejections."""


class QuantRejected(IngestError):
    """Artifact looks quantized (GGUF / int4 / int8 / awq / gptq / ...)."""


class BaseHashMismatch(IngestError):
    """Artifact base_hash does not equal the requested pool base hash."""


class OptInRequired(IngestError):
    """Dataset is not explicitly opted in to shared training."""


class SchemaError(IngestError):
    """Artifact failed schema validation."""


class SignatureError(IngestError):
    """Capture slice or manifest signature failed verification."""


class EvalGateFailed(IngestError):
    """Held-out / canary / drift gate failed; no expert is emitted."""

    def __init__(self, message: str, report: Optional[dict] = None):
        super().__init__(message)
        self.report = report or {}


class NotFound(IngestError):
    """Requested expert / job / manifest does not exist."""


# ---------------------------------------------------------------------------
# Small deterministic helpers
# ---------------------------------------------------------------------------


def canonical_json(obj: Any) -> bytes:
    """Stable JSON encoding used for every hash and signature payload."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_hex(text.encode("utf-8"))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _elapsed_ms(t0: float) -> float:
    return round((time.perf_counter() - t0) * 1000.0, 2)


# ---------------------------------------------------------------------------
# Signing identities (mock dev key unless overridden by env)
# ---------------------------------------------------------------------------

DEV_SIGNING_SEED = b"holoio-swarm-mock-signing-key-v1"  # 32 bytes, dev only
SIGNING_ENV = "HOLO_SWARM_SIGNING_KEY"  # optional 64-hex ed25519 seed


def load_signing_key(seed_hex: Optional[str] = None) -> Ed25519PrivateKey:
    """Return the mock dev signing key (or HOLO_SWARM_SIGNING_KEY if set).

    The default key is a fixed public test key: manifests and capture slices
    produced with it are marked ``mock`` and must not be treated as production
    attestations.
    """
    raw: Optional[bytes] = None
    hexval = seed_hex or os.environ.get(SIGNING_ENV)
    if hexval:
        try:
            raw = bytes.fromhex(hexval)
        except ValueError as exc:
            raise SignatureError(f"{SIGNING_ENV} is not valid hex") from exc
        if len(raw) != 32:
            raise SignatureError(f"{SIGNING_ENV} must be a 32-byte (64-hex) seed")
    if raw is None:
        raw = DEV_SIGNING_SEED
    return Ed25519PrivateKey.from_private_bytes(raw)


def public_key_hex(key: Optional[Ed25519PrivateKey] = None) -> str:
    key = key or load_signing_key()
    from cryptography.hazmat.primitives import serialization

    return key.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    ).hex()


def _sign_bytes(key: Ed25519PrivateKey, payload: bytes) -> str:
    return key.sign(payload).hex()


def _verify_bytes(pub_hex: str, sig_hex: str, payload: bytes) -> bool:
    try:
        pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(pub_hex))
        pub.verify(bytes.fromhex(sig_hex), payload)
        return True
    except (InvalidSignature, ValueError):
        return False


# ---------------------------------------------------------------------------
# PII stripping (deterministic redaction, receipts only counts + hashes)
# ---------------------------------------------------------------------------

_PII_PATTERNS: List[Tuple[str, "re.Pattern[str]"]] = [
    ("email", re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")),
    ("ssn", re.compile(r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)")),
    ("card", re.compile(r"(?<!\d)(?:\d[ \-]?){13,16}(?!\d)")),
    (
        "phone",
        re.compile(
            r"(?<!\d)(?:\+?1[\s.\-]?)?(?:\(\d{3}\)|\d{3})[\s.\-]?\d{3}[\s.\-]?\d{4}(?!\d)"
        ),
    ),
    ("ipv4", re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")),
]


def strip_pii(text: str) -> Tuple[str, Dict[str, int]]:
    """Replace common PII with typed placeholders.  Deterministic and idempotent."""
    counts: Dict[str, int] = {}
    out = text
    for kind, pat in _PII_PATTERNS:
        out, n = pat.subn(f"[REDACTED_{kind.upper()}]", out)
        if n:
            counts[kind] = n
    return out, counts


# ---------------------------------------------------------------------------
# Quantization rejection
# ---------------------------------------------------------------------------

_QUANT_NAME_RE = re.compile(
    r"(?:^|[._\-])(gguf|q[2-8](?:_[0-9a-z]+)?|awq|gptq|int4|int8|nf4|fp4|fp8|bnb|quant(?:ized)?)(?:[._\-]|$)",
    re.IGNORECASE,
)
_QUANT_OK_VALUES = {"", "none", "fp16", "f16", "fp32", "f32", "bf16", "float16", "float32"}


def detect_quant(path: Optional[Path] = None, meta: Optional[dict] = None) -> Optional[str]:
    """Return a rejection reason if the artifact is quantized, else None."""
    if path is not None:
        name = path.name.lower()
        if name.endswith(".gguf") or _QUANT_NAME_RE.search(path.name):
            return f"quantized artifact filename: {path.name}"
        try:
            with open(path, "rb") as f:
                magic = f.read(4)
            if magic == b"GGUF":
                return "GGUF magic bytes (quantized model container)"
        except OSError:
            pass
    if isinstance(meta, dict):
        if meta.get("quantized") is True:
            return "metadata.quantized is true"
        for key in ("quantization", "quant_format", "quant", "format"):
            val = meta.get(key)
            if isinstance(val, str) and val.strip().lower() not in _QUANT_OK_VALUES:
                if key == "format" and not _QUANT_NAME_RE.search(val):
                    continue
                return f"metadata.{key}={val!r} is a quantized format"
        for key in ("bits", "weight_bits"):
            val = meta.get(key)
            if isinstance(val, (int, float)) and not isinstance(val, bool) and val < 16:
                return f"metadata.{key}={val} (<16 bits)"
    return None


# ---------------------------------------------------------------------------
# Adapter representation, hashing and persistence
# ---------------------------------------------------------------------------


@dataclass
class Adapter:
    """A LoRA adapter on the LM head: dW = (alpha / r) * B @ A."""

    A: np.ndarray  # [r, d] float32
    B: np.ndarray  # [V, r] float32
    alpha: float
    meta: Dict[str, Any] = field(default_factory=dict)
    hash: str = ""

    def __post_init__(self) -> None:
        self.A = np.ascontiguousarray(self.A, dtype=np.float32)
        self.B = np.ascontiguousarray(self.B, dtype=np.float32)
        self.alpha = float(self.alpha)
        if self.A.ndim != 2 or self.B.ndim != 2:
            raise SchemaError("adapter A and B must be 2-D matrices")
        if self.A.shape[0] != self.B.shape[1]:
            raise SchemaError(
                f"adapter rank mismatch: A is {self.A.shape}, B is {self.B.shape}"
            )
        if self.B.shape[0] != VOCAB_SIZE or self.A.shape[1] != D_MODEL:
            raise SchemaError(
                f"adapter shapes {self.A.shape}/{self.B.shape} do not match tiny byte LM "
                f"(d={D_MODEL}, V={VOCAB_SIZE})"
            )
        if not (np.isfinite(self.A).all() and np.isfinite(self.B).all()):
            raise SchemaError("adapter contains non-finite values")
        if not (self.alpha > 0):
            raise SchemaError("adapter alpha must be > 0")
        digest = adapter_hash(self.A, self.B, self.alpha)
        if self.hash and self.hash != digest:
            raise SchemaError("adapter hash does not match its tensors")
        self.hash = digest

    @property
    def rank(self) -> int:
        return int(self.A.shape[0])

    @property
    def scale(self) -> float:
        return self.alpha / float(self.A.shape[0])

    @property
    def delta_W(self) -> np.ndarray:
        return (self.scale * (self.B @ self.A)).astype(np.float32)

    def to_meta(self) -> Dict[str, Any]:
        return {
            "A": self.A,
            "B": self.B,
            "alpha": np.float32(self.alpha),
            "meta_json": np.frombuffer(canonical_json(self.meta), dtype=np.uint8),
        }


def adapter_hash(A: np.ndarray, B: np.ndarray, alpha: float) -> str:
    """Content hash independent of container/zip metadata."""
    A = np.ascontiguousarray(A, dtype="<f4")
    B = np.ascontiguousarray(B, dtype="<f4")
    header = canonical_json(
        {
            "dtype": "float32-le",
            "A_shape": list(A.shape),
            "B_shape": list(B.shape),
            "alpha": round(float(alpha), 8),
        }
    )
    return sha256_hex(header + A.tobytes() + B.tobytes())


def save_adapter(path: Path, adapter: Adapter) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez(path, **adapter.to_meta())
    return path


def load_adapter(path: Path) -> Adapter:
    path = Path(path)
    if path.suffix.lower() != ".npz":
        raise SchemaError(f"unsupported adapter container: {path.name}")
    try:
        with np.load(path, allow_pickle=False) as z:
            A = np.asarray(z["A"], dtype=np.float32)
            B = np.asarray(z["B"], dtype=np.float32)
            alpha = float(np.asarray(z["alpha"]).reshape(-1)[0])
            if "meta_json" in z:
                raw = np.asarray(z["meta_json"]).tobytes()
                meta = json.loads(raw.decode("utf-8")) if raw else {}
            else:
                meta = {}
    except (OSError, KeyError, ValueError, json.JSONDecodeError) as exc:
        raise SchemaError(f"cannot read adapter {path.name}: {exc}") from exc
    return Adapter(A=A, B=B, alpha=alpha, meta=meta)


def adapter_from_lora_payload(payload: dict) -> Adapter:
    """Parse a JSON LoRA payload {A: [[...]], B: [[...]], alpha, ...}."""
    if not isinstance(payload, dict):
        raise SchemaError("LoRA payload must be an object")
    try:
        A = np.asarray(payload["A"], dtype=np.float32)
        B = np.asarray(payload["B"], dtype=np.float32)
        alpha = float(payload.get("alpha", payload.get("rank", A.shape[0])))
    except (KeyError, TypeError, ValueError) as exc:
        raise SchemaError(f"malformed LoRA payload: {exc}") from exc
    meta = {
        k: v
        for k, v in payload.items()
        if k not in ("A", "B")
    }
    if "kind" in meta and meta["kind"] == "lora":
        meta["kind"] = "lora"
    return Adapter(A=A, B=B, alpha=alpha, meta=meta)


# ---------------------------------------------------------------------------
# Tiny 272-vocab byte LM + real LoRA training (numpy)
# ---------------------------------------------------------------------------


@dataclass
class TinyByteLM:
    """Deterministic tiny byte LM used to demonstrate real LoRA training.

    Architecture: token embedding E [V, d], hidden h_i = 0.5 * mean(E[tokens[:i]])
    + 0.5 * E[tokens[i-1]], logits = h @ W.T (base head).  LoRA adapts W:
    logits += (h @ A.T) @ B.T * (alpha / r).  B is zero-initialised so the
    adapter is an exact no-op before training.
    """

    base_hash: str
    E: np.ndarray
    W: np.ndarray

    @classmethod
    def from_base_hash(cls, base_hash: str) -> "TinyByteLM":
        validate_base_hash(base_hash)
        seed = int.from_bytes(
            hashlib.sha256(("tinybyte1:" + base_hash).encode("utf-8")).digest()[:8],
            "little",
        )
        rng = np.random.default_rng(seed)
        E = rng.normal(0.0, 0.25, size=(VOCAB_SIZE, D_MODEL)).astype(np.float64)
        W = rng.normal(0.0, 0.12, size=(VOCAB_SIZE, D_MODEL)).astype(np.float64)
        return cls(base_hash=base_hash, E=E, W=W)


def validate_base_hash(base_hash: Any) -> str:
    if not isinstance(base_hash, str) or len(base_hash.strip()) < 8 or any(
        ch.isspace() for ch in base_hash
    ):
        raise IngestError(
            "base_hash must be a non-empty identifier of at least 8 non-space characters"
        )
    return base_hash.strip()


def encode_sequence(prompt: str, completion: str) -> np.ndarray:
    toks = list(prompt.encode("utf-8")) + [SEP] + list(completion.encode("utf-8")) + [EOS]
    return np.asarray(toks, dtype=np.int64)


def hidden_states(tokens: np.ndarray, E: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Causal context states for next-token prediction (all positions i>=1)."""
    emb = E[tokens]
    cs = np.cumsum(emb, axis=0)
    n = len(tokens)
    mean_ctx = cs[:-1] / np.arange(1, n, dtype=np.float64)[:, None]
    h = 0.5 * mean_ctx + 0.5 * emb[:-1]
    return h, tokens[1:]


def _logits(H: np.ndarray, W: np.ndarray, A: Optional[np.ndarray], B: Optional[np.ndarray], scale: float):
    lg = H @ W.T
    if A is not None and B is not None:
        lg = lg + ((H @ A.T) @ B.T) * scale
    return lg


def _cross_entropy(logits: np.ndarray, targets: np.ndarray, weights: Optional[np.ndarray] = None) -> Tuple[float, np.ndarray]:
    """Weighted mean cross entropy and per-token dlogits (already normalised)."""
    m = logits.max(axis=1, keepdims=True)
    ex = np.exp(logits - m)
    s = ex.sum(axis=1, keepdims=True)
    logp = logits - m - np.log(s)
    n = len(targets)
    if weights is None:
        w = np.ones(n, dtype=np.float64)
    else:
        w = np.asarray(weights, dtype=np.float64)
    wsum = float(w.sum())
    if wsum <= 0:
        wsum = 1.0
        w = np.ones(n, dtype=np.float64)
    loss = float(-(w * logp[np.arange(n), targets]).sum() / wsum)
    probs = ex / s
    dlogits = probs
    dlogits[np.arange(n), targets] -= 1.0
    dlogits *= (w / wsum)[:, None]
    return loss, dlogits


def example_loss(
    model: TinyByteLM,
    prompt: str,
    completion: str,
    A: Optional[np.ndarray] = None,
    B: Optional[np.ndarray] = None,
    scale: float = 1.0,
) -> float:
    tok = encode_sequence(prompt, completion)
    H, y = hidden_states(tok, model.E)
    lg = _logits(H, model.W, A, B, scale)
    loss, _ = _cross_entropy(lg, y)
    return loss


def dataset_loss(
    model: TinyByteLM,
    examples: Sequence[dict],
    adapter: Optional[Adapter] = None,
) -> float:
    """Token-weighted mean cross entropy over examples (no raw text retained)."""
    if not examples:
        return float("nan")
    A = adapter.A if adapter is not None else None
    B = adapter.B if adapter is not None else None
    scale = adapter.scale if adapter is not None else 1.0
    total = 0.0
    total_w = 0.0
    for ex in examples:
        tok = encode_sequence(ex["prompt"], ex["completion"])
        H, y = hidden_states(tok, model.E)
        lg = _logits(H, model.W, A, B, scale)
        n = len(y)
        w = float(ex.get("weight", 1.0))
        loss, _ = _cross_entropy(lg, y)
        total += loss * n * w
        total_w += n * w
    return total / total_w if total_w > 0 else float("nan")


def train_lora(
    model: TinyByteLM,
    examples: Sequence[dict],
    rank: int = LORA_DEFAULTS["rank"],
    alpha: Optional[float] = None,
    steps: int = LORA_DEFAULTS["steps"],
    lr: float = LORA_DEFAULTS["lr"],
    weight_decay: float = LORA_DEFAULTS["weight_decay"],
    seed: int = LORA_DEFAULTS["seed"],
    arm: str = "lora",
    progress_cb=None,
) -> Tuple[Adapter, Dict[str, Any]]:
    """Weighted SFT of a rank-r LoRA adapter on the LM head (numpy, Adam).

    ``arm="hera"`` is a stub A/B arm per SPEC §3 stage 3 and raises IngestError.
    """
    if arm == "hera":
        raise IngestError(
            "HERA arm is a stub in this worker (A/B research arm only; not implemented)"
        )
    if arm != "lora":
        raise IngestError(f"unknown training arm: {arm!r}")
    if not examples:
        raise IngestError("no training examples supplied")
    if rank < 1 or rank > D_MODEL:
        raise IngestError(f"rank must be in [1, {D_MODEL}], got {rank}")
    if steps < 0:
        raise IngestError("steps must be >= 0")
    alpha = float(rank if alpha is None else alpha)
    if alpha <= 0:
        raise IngestError("alpha must be > 0")

    scale = alpha / float(rank)
    rng = np.random.default_rng(seed)
    A = rng.normal(0.0, 0.02, size=(rank, D_MODEL)).astype(np.float64)
    B = np.zeros((VOCAB_SIZE, rank), dtype=np.float64)

    prepared = []
    for ex in examples:
        tok = encode_sequence(ex["prompt"], ex["completion"])
        H, y = hidden_states(tok, model.E)
        w = np.full(len(y), float(ex.get("weight", 1.0)), dtype=np.float64)
        prepared.append((H, y, w))

    def total_loss() -> float:
        tot, wsum = 0.0, 0.0
        for H, y, w in prepared:
            lg = _logits(H, model.W, A, B, scale)
            loss, _ = _cross_entropy(lg, y, w)
            tot += loss * float(w.sum())
            wsum += float(w.sum())
        return tot / wsum if wsum else float("nan")

    initial_loss = total_loss()
    m_A = np.zeros_like(A)
    v_A = np.zeros_like(A)
    m_B = np.zeros_like(B)
    v_B = np.zeros_like(B)
    beta1, beta2, eps = 0.9, 0.999, 1e-8

    for step in range(1, steps + 1):
        # gradient accumulation normalised by total token weight
        total_w = sum(float(w.sum()) for _, _, w in prepared) or 1.0
        gA = np.zeros_like(A)
        gB = np.zeros_like(B)
        for H, y, w in prepared:
            z = H @ A.T  # [m, r]
            lg = H @ model.W.T + (z @ B.T) * scale
            # weighted mean CE: dlogits with weights normalised by total_w
            _, dl = _cross_entropy(lg, y, w)
            dl = dl * (float(w.sum()) / total_w)
            gB += scale * (dl.T @ z)
            dz = scale * (dl @ B)
            gA += dz.T @ H
        for P, g, m, v in ((A, gA, m_A, v_A), (B, gB, m_B, v_B)):
            m *= beta1
            m += (1 - beta1) * g
            v *= beta2
            v += (1 - beta2) * (g * g)
            mhat = m / (1 - beta1 ** step)
            vhat = v / (1 - beta2 ** step)
            P -= lr * (mhat / (np.sqrt(vhat) + eps) + weight_decay * P)
        if progress_cb is not None and (step == steps or step % max(1, steps // 4) == 0):
            progress_cb(step, steps, total_loss())

    final_loss = total_loss()
    meta = {
        "kind": "lora",
        "base_hash": model.base_hash,
        "rank": int(rank),
        "alpha": float(alpha),
        "arm": arm,
        "steps": int(steps),
        "lr": float(lr),
        "weight_decay": float(weight_decay),
        "seed": int(seed),
        "n_train": len(examples),
        "source": "trained",
    }
    adapter = Adapter(A=A, B=B, alpha=alpha, meta=meta)
    info = {
        "method": "lora",
        "arm": arm,
        "rank": int(rank),
        "alpha": float(alpha),
        "steps": int(steps),
        "lr": float(lr),
        "weight_decay": float(weight_decay),
        "seed": int(seed),
        "n_train": len(examples),
        "initial_train_loss": round(initial_loss, 6),
        "final_train_loss": round(final_loss, 6),
    }
    return adapter, info


# ---------------------------------------------------------------------------
# Eval probes, held-out split, eval gate
# ---------------------------------------------------------------------------

CANARY_PROBES: List[Tuple[str, str]] = [
    ("canary alpha", "the quick brown fox jumps over the lazy dog 0123456789"),
    ("pool check beta", "ABCDEFGHIJKLMNOPQRSTUVWXYZ abcdefghijklmnopqrstuvwxyz"),
    ("schema gamma", '{"a": 1, "b": [2, 3], "ok": true}'),
    ("zero delta", "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f"),
    ("wire check", "GET /v1/health HTTP/1.1\r\nHost: localhost\r\n\r\n"),
    ("ack packet", "\x45\x00\x00\x28\x00\x01\x00\x00\x40\x06\x00\x00\x7f\x00\x00\x01"),
]


def _json_probe(name: str, completion: str) -> dict:
    return {"prompt": name, "completion": completion}


def canary_examples() -> List[dict]:
    return [_json_probe(p, c) for p, c in CANARY_PROBES]


def reference_probes(base_hash: str) -> List[dict]:
    """Deterministic generic 'external' probes seeded from the base hash.

    These stand in for existing experts' held-out probes for the drift check.
    They are disjoint from CANARY_PROBES so canary retention and existing-expert
    drift are measured on different sets.
    """
    seed = int.from_bytes(
        hashlib.sha256(("refprobes:" + base_hash).encode("utf-8")).digest()[:8], "little"
    )
    rng = np.random.default_rng(seed)
    alphabet = np.frombuffer(
        b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 .,:;{}[]()\"'-_/\\\n\t",
        dtype=np.uint8,
    )
    probes = []
    for i in range(5):
        p_len = int(rng.integers(8, 20))
        c_len = int(rng.integers(20, 44))
        p = bytes(rng.choice(alphabet, size=p_len)).decode("ascii", errors="ignore")
        c = bytes(rng.choice(alphabet, size=c_len)).decode("ascii", errors="ignore")
        probes.append({"prompt": f"reference {i}: {p}", "completion": c})
    return probes


def split_examples(
    examples: Sequence[dict], holdout_mod: int = 5
) -> Tuple[List[dict], List[dict]]:
    """Deterministic held-out split by content hash; both sides guaranteed non-empty."""
    if len(examples) < 2:
        raise IngestError(
            "insufficient verified examples: need at least 2 (1 train + 1 held-out)"
        )
    train: List[dict] = []
    held: List[dict] = []
    for ex in examples:
        key = sha256_text(ex["prompt"] + "\x00" + ex["completion"])
        bucket = int(key[:8], 16) % holdout_mod
        (held if bucket == 0 else train).append(ex)
    if not held:
        held.append(train.pop())
    if not train:
        train.append(held.pop())
    return train, held


def _relative(after: float, before: float) -> float:
    if not math.isfinite(before) or before <= 0:
        return float("inf") if not math.isfinite(after) else 0.0
    return (after - before) / before


def evaluate(
    model: TinyByteLM,
    adapter: Optional[Adapter],
    held_out: Optional[Sequence[dict]] = None,
    max_drift: float = MAX_DRIFT,
    require_improvement: bool = True,
    min_relative_improvement: float = 0.0,
) -> Dict[str, Any]:
    """Held-out improvement + canary check + existing-expert drift check.

    Gates:
      * held_out (when examples exist): adapter loss must be strictly lower than
        base loss by at least ``min_relative_improvement``; finite.
      * canary: abs relative loss drift < max_drift.
      * drift (reference probes standing in for existing experts' probes):
        abs relative loss drift < max_drift.
    """
    report: Dict[str, Any] = {
        "schema": "holoio.swarm.eval_report/1",
        "base_hash": model.base_hash,
        "max_drift": float(max_drift),
        "drift_method": DRIFT_METHOD_NOTE,
        "probes": {
            "canary_probes_hash": sha256_hex(canonical_json([list(p) for p in CANARY_PROBES])),
            "reference_probes_hash": sha256_hex(
                canonical_json(reference_probes(model.base_hash))
            ),
        },
    }
    gates: Dict[str, bool] = {}

    if held_out is not None and len(held_out) > 0:
        base_ho = dataset_loss(model, held_out, None)
        adp_ho = dataset_loss(model, held_out, adapter) if adapter is not None else base_ho
        rel = _relative(adp_ho, base_ho)
        improved = bool(
            math.isfinite(adp_ho)
            and math.isfinite(base_ho)
            and adp_ho < base_ho
            and rel <= -abs(min_relative_improvement)
        )
        report["held_out"] = {
            "n": len(held_out),
            "base_loss": round(base_ho, 6),
            "adapter_loss": round(adp_ho, 6),
            "delta_loss": round(adp_ho - base_ho, 6),
            "relative_change": round(rel, 6),
            "improved": improved,
            "passed": improved or (not require_improvement),
        }
        gates["held_out"] = bool(report["held_out"]["passed"])
    else:
        report["held_out"] = {"skipped": True, "reason": "no per-example data (adapter artifact)"}
        gates["held_out"] = True

    canaries = canary_examples()
    base_c = dataset_loss(model, canaries, None)
    adp_c = dataset_loss(model, canaries, adapter) if adapter is not None else base_c
    canary_drift = abs(_relative(adp_c, base_c))
    canary_pass = bool(math.isfinite(canary_drift) and canary_drift < max_drift)
    report["canary"] = {
        "n": len(canaries),
        "base_loss": round(base_c, 6),
        "adapter_loss": round(adp_c, 6),
        "signed_drift": round(_relative(adp_c, base_c), 6),
        "abs_drift": round(canary_drift, 6),
        "passed": canary_pass,
    }
    gates["canary"] = canary_pass

    refs = reference_probes(model.base_hash)
    base_r = dataset_loss(model, refs, None)
    adp_r = dataset_loss(model, refs, adapter) if adapter is not None else base_r
    ref_drift = abs(_relative(adp_r, base_r))
    ref_pass = bool(math.isfinite(ref_drift) and ref_drift < max_drift)
    report["drift"] = {
        "n": len(refs),
        "base_loss": round(base_r, 6),
        "adapter_loss": round(adp_r, 6),
        "signed_drift": round(_relative(adp_r, base_r), 6),
        "abs_drift": round(ref_drift, 6),
        "threshold": float(max_drift),
        "passed": ref_pass,
    }
    gates["drift"] = ref_pass

    report["gates"] = gates
    report["passed"] = bool(all(gates.values()))
    # honest summary beyond the raw gate: the tiny model is an untrained random base
    report["notes"] = (
        "tiny 272-vocab byte LM demo; base weights are deterministic from base_hash, so "
        "absolute losses are not a capability claim — gates only test trainability and "
        "bounded drift between base and adapter"
    )
    return report


# ---------------------------------------------------------------------------
# Fingerprint (delegates to swarm.router when present, deterministic placeholder)
# ---------------------------------------------------------------------------


def _vector_hash(method: str, vec: np.ndarray) -> str:
    v = np.ascontiguousarray(vec, dtype="<f4")
    return sha256_hex(canonical_json({"method": method, "dim": int(v.size)}) + v.tobytes())


def _normalize_fingerprint_result(result: Any, method: str) -> Dict[str, Any]:
    if isinstance(result, dict):
        out = dict(result)
        out.setdefault("method", method)
        vec = out.get("vector")
        if vec is not None and "hash" not in out:
            v = np.asarray(vec, dtype=np.float32).ravel()
            out["vector"] = [float(x) for x in v]
            out["hash"] = _vector_hash(str(out["method"]), v)
        return out
    if isinstance(result, (bytes, bytearray)):
        return {"method": method, "hash": bytes(result).hex(), "vector": None}
    if isinstance(result, str):
        return {"method": method, "hash": result, "vector": None}
    arr = np.asarray(result, dtype=np.float32).ravel()
    return {
        "method": method,
        "vector": [float(x) for x in arr],
        "dim": int(arr.size),
        "hash": _vector_hash(method, arr),
    }


def compute_fingerprint(A: np.ndarray, B: np.ndarray) -> Dict[str, Any]:
    """Arrow-style adapter fingerprint.

    If ``swarm.router`` exists and exposes ``fingerprint(A, B)`` (or
    ``compute_fingerprint``), delegate to it.  Otherwise return a deterministic
    placeholder: the top right singular vector of dW = B @ A (the Arrow
    prototype definition in SPEC §2) plus its hash.
    """
    router = None
    try:
        router = importlib.import_module("swarm.router")
    except ImportError:
        router = None
    if router is not None:
        fn = getattr(router, "fingerprint", None) or getattr(
            router, "compute_fingerprint", None
        )
        if callable(fn):
            try:
                res = fn(np.asarray(A, dtype=np.float32), np.asarray(B, dtype=np.float32))
                return _normalize_fingerprint_result(res, "router")
            except Exception as exc:  # fall back honestly, record why
                fallback = _placeholder_fingerprint(A, B)
                fallback["router_error"] = f"{type(exc).__name__}: {exc}"
                return fallback
    return _placeholder_fingerprint(A, B)


def _placeholder_fingerprint(A: np.ndarray, B: np.ndarray) -> Dict[str, Any]:
    A = np.asarray(A, dtype=np.float64)
    B = np.asarray(B, dtype=np.float64)
    M = B @ A  # [V, d]
    try:
        U, S, Vt = np.linalg.svd(M, full_matrices=False)
        v = Vt[0]
        n = float(np.linalg.norm(v))
        if n > 0:
            v = v / n
    except np.linalg.LinAlgError:
        v = np.zeros(D_MODEL, dtype=np.float64)
        S = np.zeros(1, dtype=np.float64)
    vec = v.astype(np.float32)
    return {
        "method": "placeholder.svd_ba",
        "vector": [float(x) for x in vec],
        "dim": int(vec.size),
        "singular_values_top4": [float(x) for x in np.asarray(S)[:4]],
        "update_frobenius": round(float(np.linalg.norm(M)), 6),
        "hash": _vector_hash("placeholder.svd_ba", vec),
    }


# ---------------------------------------------------------------------------
# Capture slice signing (mock Ed25519)
# ---------------------------------------------------------------------------


def sign_capture_slice(
    examples: Sequence[dict],
    base_hash: str,
    opt_in: bool = True,
    signer: str = "did:holo:mock-verifier",
    key: Optional[Ed25519PrivateKey] = None,
) -> Dict[str, Any]:
    """Create a mock signed, verified capture slice.

    The signature covers canonical JSON of every payload field except
    ``signature``.  This is a mock signer identity; the schema is production
    shaped but the key is a public dev key unless HOLO_SWARM_SIGNING_KEY is set.
    """
    validate_base_hash(base_hash)
    key = key or load_signing_key()
    payload = {
        "kind": "capture_slice",
        "schema": CAPTURE_SCHEMA,
        "base_hash": base_hash,
        "opt_in": bool(opt_in),
        "signer": signer,
        "examples": list(examples),
    }
    sig = _sign_bytes(key, canonical_json(payload))
    return {
        **payload,
        "signature": {
            "alg": "ed25519",
            "key": public_key_hex(key),
            "value": sig,
            "mock": True,
        },
    }


def verify_capture_slice(obj: dict) -> None:
    """Verify a capture slice signature; raises SignatureError on failure."""
    if not isinstance(obj, dict) or obj.get("kind") != "capture_slice":
        raise SignatureError("not a capture_slice artifact")
    sig = obj.get("signature")
    if not isinstance(sig, dict) or sig.get("alg") != "ed25519":
        raise SignatureError("capture slice lacks an ed25519 signature")
    payload = {k: v for k, v in obj.items() if k != "signature"}
    ok = _verify_bytes(
        str(sig.get("key", "")), str(sig.get("value", "")), canonical_json(payload)
    )
    if not ok:
        raise SignatureError("capture slice signature verification failed")


# ---------------------------------------------------------------------------
# Manifest signing / verification
# ---------------------------------------------------------------------------


def manifest_hash(manifest: dict) -> str:
    unsigned = {k: v for k, v in manifest.items() if k not in ("signature", "manifest_hash")}
    return sha256_hex(canonical_json(unsigned))


def sign_manifest(
    manifest: dict, key: Optional[Ed25519PrivateKey] = None
) -> Dict[str, Any]:
    key = key or load_signing_key()
    unsigned = {k: v for k, v in manifest.items() if k not in ("signature", "manifest_hash")}
    mh = sha256_hex(canonical_json(unsigned))
    payload = {**unsigned, "manifest_hash": mh}
    sig = _sign_bytes(key, canonical_json(payload))
    payload["signature"] = {
        "alg": "ed25519",
        "key": public_key_hex(key),
        "value": sig,
        "mock": True,
    }
    return payload


def verify_manifest(manifest: dict) -> bool:
    if not isinstance(manifest, dict):
        return False
    sig = manifest.get("signature")
    if not isinstance(sig, dict) or sig.get("alg") != "ed25519":
        return False
    unsigned = {k: v for k, v in manifest.items() if k not in ("signature", "manifest_hash")}
    mh = sha256_hex(canonical_json(unsigned))
    if mh != manifest.get("manifest_hash"):
        return False
    payload = {**unsigned, "manifest_hash": mh}
    return _verify_bytes(str(sig.get("key", "")), str(sig.get("value", "")), canonical_json(payload))


# ---------------------------------------------------------------------------
# Store / registry / mock finalized slots
# ---------------------------------------------------------------------------


class SwarmStore:
    """Local content-addressed store for adapters, manifests, jobs and slots."""

    def __init__(self, home: Optional[Path | str] = None):
        env_home = os.environ.get(SWARM_HOME_ENV)
        self.home = Path(home or env_home or (Path.cwd() / DEFAULT_HOME_DIRNAME)).expanduser().resolve()
        for sub in ("objects/adapters", "manifests", "jobs", "pulled"):
            (self.home / sub).mkdir(parents=True, exist_ok=True)
        self.registry_path = self.home / "registry.json"
        self.slots_path = self.home / "slots.jsonl"
        self.bindings_path = self.home / "bindings.jsonl"
        self._registry = self._load_registry()

    # -- registry -----------------------------------------------------------
    def _default_registry(self) -> dict:
        return {
            "schema": REGISTRY_SCHEMA,
            "active": {},
            "experts": {},
            "next_slot": 1000,
            "last_finalized_slot": None,
        }

    def _load_registry(self) -> dict:
        if self.registry_path.exists():
            try:
                data = json.loads(self.registry_path.read_text())
                if isinstance(data, dict):
                    base = self._default_registry()
                    base.update(data)
                    return base
            except json.JSONDecodeError:
                pass
        return self._default_registry()

    def _save_registry(self) -> None:
        tmp = self.registry_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self._registry, indent=2, sort_keys=True))
        tmp.replace(self.registry_path)

    def _append_jsonl(self, path: Path, record: dict) -> None:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, sort_keys=True) + "\n")

    def _read_jsonl(self, path: Path) -> List[dict]:
        if not path.exists():
            return []
        out = []
        for line in path.read_text().splitlines():
            if line.strip():
                out.append(json.loads(line))
        return out

    # -- adapters -----------------------------------------------------------
    def adapter_path(self, adapter_hash_hex: str) -> Path:
        return self.home / "objects" / "adapters" / f"{adapter_hash_hex}.npz"

    def save_adapter(self, adapter: Adapter) -> str:
        path = self.adapter_path(adapter.hash)
        if not path.exists():
            save_adapter(path, adapter)
        return adapter.hash

    def load_adapter(self, adapter_hash_hex: str) -> Adapter:
        path = self.adapter_path(adapter_hash_hex)
        if not path.exists():
            raise NotFound(f"adapter object not found: {adapter_hash_hex}")
        adapter = load_adapter(path)
        if adapter.hash != adapter_hash_hex:
            raise SchemaError(
                f"adapter object hash mismatch: expected {adapter_hash_hex}, got {adapter.hash}"
            )
        return adapter

    # -- manifests ----------------------------------------------------------
    def manifest_path(self, expert_id: str) -> Path:
        return self.home / "manifests" / f"{expert_id}.json"

    def save_manifest(self, manifest: dict) -> Path:
        path = self.manifest_path(manifest["expert_id"])
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(manifest, indent=2, sort_keys=True))
        tmp.replace(path)
        return path

    def load_manifest(self, expert_id: str) -> dict:
        path = self.manifest_path(expert_id)
        if not path.exists():
            raise NotFound(f"manifest not found: {expert_id}")
        manifest = json.loads(path.read_text())
        if not verify_manifest(manifest):
            raise SignatureError(f"manifest signature/hash verification failed: {expert_id}")
        return manifest

    # -- jobs ---------------------------------------------------------------
    def job_path(self, job_id: str) -> Path:
        return self.home / "jobs" / f"{job_id}.json"

    def save_job(self, job: dict) -> Path:
        path = self.job_path(job["job_id"])
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(job, indent=2, sort_keys=True))
        tmp.replace(path)
        return path

    def load_job(self, job_id: str) -> dict:
        path = self.job_path(job_id)
        if not path.exists():
            raise NotFound(f"job not found: {job_id}")
        return json.loads(path.read_text())

    # -- finalized slots ----------------------------------------------------
    def next_mock_slot(self) -> int:
        last = self._registry.get("last_finalized_slot")
        nxt = self._registry.get("next_slot", 1000)
        return max(int(nxt), (int(last) + 1) if last is not None else 0)

    def finalize_slot(self, expert_id: str, manifest_hash_hex: str, domain: str, slot: Optional[int] = None) -> int:
        """Mock finalized-slot inclusion.  Slots are monotonically increasing."""
        last = self._registry.get("last_finalized_slot")
        target = self.next_mock_slot() if slot is None else int(slot)
        if last is not None and target <= int(last):
            raise IngestError(
                f"slot {target} is not newer than last finalized slot {last} (mock finality)"
            )
        rec = {
            "slot": target,
            "expert_id": expert_id,
            "manifest_hash": manifest_hash_hex,
            "domain": domain,
            "finalized": True,
            "finality": "mock",
            "finalized_at": now_iso(),
        }
        self._append_jsonl(self.slots_path, rec)
        self._append_jsonl(self.bindings_path, rec)
        self._registry["last_finalized_slot"] = target
        self._registry["next_slot"] = target + 1
        return target

    def slot_ledger(self) -> List[dict]:
        return self._read_jsonl(self.slots_path)

    def bindings(self, domain: Optional[str] = None) -> List[dict]:
        rows = self._read_jsonl(self.bindings_path)
        if domain is not None:
            rows = [r for r in rows if r.get("domain") == domain]
        return sorted(rows, key=lambda r: int(r["slot"]))

    def resolve_binding(self, domain: str, slot: Optional[int] = None) -> Optional[dict]:
        """Slot fixes which manifest was eligible: latest binding with slot <= slot."""
        rows = self.bindings(domain)
        if slot is not None:
            rows = [r for r in rows if int(r["slot"]) <= int(slot)]
        return rows[-1] if rows else None

    def resolve_active(self, domain: str, slot: Optional[int] = None) -> Optional[dict]:
        binding = self.resolve_binding(domain, slot)
        if binding is None:
            return None
        manifest = self.load_manifest(binding["expert_id"])
        if manifest.get("manifest_hash") != binding.get("manifest_hash"):
            raise SignatureError(
                f"active binding manifest hash mismatch for {binding['expert_id']}"
            )
        return manifest

    def promote(self, expert_id: str, slot: Optional[int] = None, key: Optional[Ed25519PrivateKey] = None) -> dict:
        """Promote a staged manifest at a mock finalized slot (re-signs manifest)."""
        manifest = self.load_manifest(expert_id)
        domain = manifest["domain"]
        # First finalize at the slot ledger (validates monotonic mock finality).
        # We need the manifest hash after promotion fields are added, so compute
        # the updated manifest first, then finalize, then store/bind.
        last = self._registry.get("last_finalized_slot")
        target = self.next_mock_slot() if slot is None else int(slot)
        if last is not None and target <= int(last):
            raise IngestError(
                f"slot {target} is not newer than last finalized slot {last} (mock finality)"
            )
        updated = copy.deepcopy(manifest)
        updated.pop("signature", None)
        updated.pop("manifest_hash", None)
        updated["promotion"] = {
            "status": "promoted",
            "finalized": True,
            "slot": target,
            "finality": "mock",
            "promoted_at": now_iso(),
        }
        signed = sign_manifest(updated, key=key)
        final_slot = self.finalize_slot(expert_id, signed["manifest_hash"], domain, slot=target)
        assert final_slot == target
        self.save_manifest(signed)
        self._registry["active"][domain] = {
            "expert_id": expert_id,
            "manifest_hash": signed["manifest_hash"],
            "slot": target,
        }
        entry = self._registry["experts"].setdefault(expert_id, {})
        entry.update(
            {
                "expert_id": expert_id,
                "domain": domain,
                "base_hash": signed["base_hash"],
                "adapter_hash": signed["adapter_hash"],
                "manifest_hash": signed["manifest_hash"],
                "promotion_slot": target,
                "status": "promoted",
            }
        )
        self._save_registry()
        return signed

    def register_expert(self, manifest: dict, job_id: str) -> None:
        self._registry["experts"][manifest["expert_id"]] = {
            "expert_id": manifest["expert_id"],
            "domain": manifest["domain"],
            "base_hash": manifest["base_hash"],
            "adapter_hash": manifest["adapter_hash"],
            "manifest_hash": manifest.get("manifest_hash"),
            "promotion_slot": manifest.get("promotion", {}).get("slot"),
            "status": manifest.get("promotion", {}).get("status", "staged"),
            "job_id": job_id,
            "created_at": manifest.get("created_at"),
        }
        self._save_registry()

    def list_experts(self, domain: Optional[str] = None) -> List[dict]:
        vals = list(self._registry.get("experts", {}).values())
        if domain is not None:
            vals = [v for v in vals if v.get("domain") == domain]
        return sorted(vals, key=lambda v: (v.get("domain", ""), v.get("created_at", "")))


# ---------------------------------------------------------------------------
# Serve session: in-flight requests stay pinned to the manifest they started on
# ---------------------------------------------------------------------------


class ServeSession:
    """A request session pinned to the manifest active at session start.

    The manifest + adapter are snapshotted into memory in ``__init__``; later
    promotions update the store's active binding for *new* sessions only.
    """

    def __init__(self, store: SwarmStore, domain: str, slot: Optional[int] = None):
        self.store = store
        self.domain = domain
        manifest = store.resolve_active(domain, slot=slot)
        if manifest is None:
            raise NotFound(f"no promoted expert for domain {domain!r}")
        self.manifest = copy.deepcopy(manifest)
        self.expert_id = manifest["expert_id"]
        self.manifest_hash = manifest["manifest_hash"]
        self.adapter_hash = manifest["adapter_hash"]
        self.base_hash = manifest["base_hash"]
        self.promotion_slot = manifest.get("promotion", {}).get("slot")
        self.model = TinyByteLM.from_base_hash(self.base_hash)
        self.adapter = store.load_adapter(self.adapter_hash)
        self.pinned_at = now_iso()

    def score(self, prompt: str, completion: str) -> Dict[str, Any]:
        loss = example_loss(
            self.model,
            prompt,
            completion,
            self.adapter.A.astype(np.float64),
            self.adapter.B.astype(np.float64),
            self.adapter.scale,
        )
        return {
            "loss": round(float(loss), 6),
            "expert_id": self.expert_id,
            "manifest_hash": self.manifest_hash,
            "adapter_hash": self.adapter_hash,
            "slot": self.promotion_slot,
        }

    def predict_next(self, prompt: str) -> Dict[str, Any]:
        toks = list(prompt.encode("utf-8")) + [SEP]
        arr = np.asarray(toks, dtype=np.int64)
        H, _ = hidden_states(arr, self.model.E)
        h = H[-1:]
        lg = _logits(h, self.model.W, self.adapter.A.astype(np.float64), self.adapter.B.astype(np.float64), self.adapter.scale)
        token = int(np.argmax(lg[0]))
        return {
            "token": token,
            "byte": token if token < 256 else None,
            "expert_id": self.expert_id,
            "manifest_hash": self.manifest_hash,
            "adapter_hash": self.adapter_hash,
            "slot": self.promotion_slot,
        }

    def finish(self, result: Any = None) -> Dict[str, Any]:
        return {
            "expert_id": self.expert_id,
            "manifest_hash": self.manifest_hash,
            "adapter_hash": self.adapter_hash,
            "base_hash": self.base_hash,
            "domain": self.domain,
            "slot": self.promotion_slot,
            "pinned_at": self.pinned_at,
            "finished_at": now_iso(),
            "result": result,
        }


# ---------------------------------------------------------------------------
# Artifact loading / validation
# ---------------------------------------------------------------------------


def _load_json_artifact(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SchemaError(f"cannot parse JSON artifact {path.name}: {exc}") from exc


def _parse_jsonl_lines(path: Path) -> Tuple[Optional[dict], List[Any]]:
    """Parse jsonl into (meta dict | None, raw rows).  First line may be `_meta`."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        raise SchemaError(f"cannot read {path.name}: {exc}") from exc
    meta: Optional[dict] = None
    rows: List[Any] = []
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            raise SchemaError(f"{path.name}:{i+1}: invalid JSON: {exc.msg}") from exc
        if isinstance(obj, dict) and "_meta" in obj and meta is None and not rows:
            meta = obj["_meta"] if isinstance(obj["_meta"], dict) else {}
            continue
        if isinstance(obj, dict) and obj.get("type") == "meta" and meta is None and not rows:
            meta = {k: v for k, v in obj.items() if k != "type"}
            continue
        rows.append(obj)
    return meta, rows


@dataclass
class LoadedArtifact:
    kind: str  # "examples" | "lora" | "full_ft_diff"
    base_hash: str
    artifact_sha256: str
    artifact_name: str
    examples: List[dict] = field(default_factory=list)  # validated, PII-stripped, deduped
    adapter: Optional[Adapter] = None
    full_diff_fit: Optional[Dict[str, Any]] = None
    validate_summary: Dict[str, Any] = field(default_factory=dict)
    meta: Dict[str, Any] = field(default_factory=dict)


def _clean_example(raw: dict) -> dict:
    """Schema check + PII strip for one raw example (no raw text kept in errors)."""
    if not isinstance(raw, dict):
        raise SchemaError("example is not an object")
    prompt = raw.get("prompt")
    completion = raw.get("completion")
    if not isinstance(prompt, str) or not prompt.strip():
        raise SchemaError("example.prompt must be a non-empty string")
    if not isinstance(completion, str) or not completion.strip():
        raise SchemaError("example.completion must be a non-empty string")
    clean_prompt, c1 = strip_pii(prompt)
    clean_completion, c2 = strip_pii(completion)
    counts: Dict[str, int] = {}
    for k, v in list(c1.items()) + list(c2.items()):
        counts[k] = counts.get(k, 0) + v
    out = {
        "prompt": clean_prompt,
        "completion": clean_completion,
        "weight": float(raw.get("weight", 1.0)),
        "verification": copy.deepcopy(raw.get("verification")),
        "has_payment": ("payment" in raw and raw.get("payment") is not None),
        "slot": raw.get("slot"),
        "opt_in": raw.get("opt_in", True),
    }
    for extra in ("source", "receipt_hash", "domain"):
        if extra in raw:
            out[extra] = raw[extra]
    return {"_clean": out, "_pii": counts}


def validate_examples_artifact(
    path: Path, cli_base: Optional[str], opt_in_cli: Optional[bool], meta: Optional[dict], rows: List[Any]
) -> LoadedArtifact:
    """Validate jsonl / capture-slice payload -> cleaned examples."""
    # Quant flags in metadata reject immediately.
    qreason = detect_quant(path, meta)
    if qreason:
        raise QuantRejected(qreason)

    declared_base: Optional[str] = None
    if isinstance(meta, dict) and meta.get("base_hash"):
        declared_base = validate_base_hash(meta["base_hash"])
    cli_base_norm = validate_base_hash(cli_base) if cli_base else None
    if cli_base_norm and declared_base and cli_base_norm != declared_base:
        raise BaseHashMismatch(
            f"base_hash mismatch: artifact declares {declared_base[:16]}… but --base is {cli_base_norm[:16]}…"
        )
    base_hash = cli_base_norm or declared_base
    if not base_hash:
        raise SchemaError("base_hash is required (in artifact metadata or --base)")

    # Opt-in: explicit artifact false cannot be overridden by CLI.
    declared_opt: Optional[bool] = None
    if isinstance(meta, dict) and "opt_in" in meta:
        declared_opt = bool(meta.get("opt_in"))
    if declared_opt is None:
        effective_opt = bool(opt_in_cli)
    else:
        effective_opt = declared_opt
    if declared_opt is False:
        raise OptInRequired("artifact declares opt_in=false; shared training refused")
    if not effective_opt:
        raise OptInRequired(
            "dataset is not opted in to shared training (need metadata opt_in=true or --opt-in)"
        )

    seen = set()
    cleaned: List[dict] = []
    counts = {
        "rows": len(rows),
        "malformed": 0,
        "opt_out": 0,
        "deduped": 0,
        "pii_redactions": {},
        "row_base_hash_mismatch": 0,
    }
    for raw in rows:
        if isinstance(raw, dict) and raw.get("base_hash"):
            try:
                rb = validate_base_hash(raw["base_hash"])
            except IngestError:
                counts["malformed"] += 1
                continue
            if rb != base_hash:
                counts["row_base_hash_mismatch"] += 1
                raise BaseHashMismatch(
                    "base_hash mismatch: an example declares a different base_hash than the pool base"
                )
        try:
            wrapped = _clean_example(raw)
        except SchemaError:
            counts["malformed"] += 1
            continue
        ex = wrapped["_clean"]
        for k, v in wrapped["_pii"].items():
            counts["pii_redactions"][k] = counts["pii_redactions"].get(k, 0) + v
        if ex.get("opt_in") is False:
            counts["opt_out"] += 1
            continue
        key = sha256_text(ex["prompt"] + "\x00" + ex["completion"])
        if key in seen:
            counts["deduped"] += 1
            continue
        seen.add(key)
        cleaned.append(ex)
    counts["valid_examples"] = len(cleaned)
    if not cleaned:
        raise SchemaError("no valid examples remain after schema validation")

    return LoadedArtifact(
        kind="examples",
        base_hash=base_hash,
        artifact_sha256=sha256_file(path),
        artifact_name=path.name,
        examples=cleaned,
        validate_summary={
            "kind": "examples",
            "format": "jsonl" if meta is not None else "json",
            "schema": "prompt/completion strings",
            "base_hash": base_hash,
            "opt_in": True,
            "counts": counts,
        },
        meta=meta or {},
    )


def validate_capture_slice(path: Path, obj: dict, cli_base: Optional[str]) -> LoadedArtifact:
    verify_capture_slice(obj)
    meta = {
        "base_hash": obj.get("base_hash"),
        "opt_in": bool(obj.get("opt_in")),
        "signer": obj.get("signer"),
        "signature_verified": True,
    }
    examples = obj.get("examples")
    if not isinstance(examples, list):
        raise SchemaError("capture slice examples must be a list")
    loaded = validate_examples_artifact(path, cli_base, False, meta, examples)
    loaded.validate_summary["kind"] = "capture_slice"
    loaded.validate_summary["format"] = "capture_slice"
    loaded.validate_summary["signature"] = {
        "verified": True,
        "alg": "ed25519",
        "signer": obj.get("signer"),
        "key": obj.get("signature", {}).get("key"),
        "mock": bool(obj.get("signature", {}).get("mock", True)),
    }
    loaded.meta = meta
    return loaded


def low_rank_fit(diff: np.ndarray, rank: int) -> Tuple[np.ndarray, np.ndarray, float]:
    """Truncated SVD: diff [V, d] ~ (alpha/r) B A with alpha=r -> B @ A."""
    diff = np.asarray(diff, dtype=np.float64)
    if diff.ndim != 2 or diff.shape != (VOCAB_SIZE, D_MODEL):
        raise SchemaError(
            f"full fine-tune diff must have shape {(VOCAB_SIZE, D_MODEL)}, got {diff.shape}"
        )
    if not np.isfinite(diff).all():
        raise SchemaError("full fine-tune diff contains non-finite values")
    if rank < 1 or rank > min(diff.shape):
        raise IngestError(f"rank must be in [1, {min(diff.shape)}]")
    U, S, Vt = np.linalg.svd(diff, full_matrices=False)
    B = U[:, :rank] * S[:rank]  # [V, r]
    A = Vt[:rank, :]  # [r, d]
    approx = B @ A
    denom = float(np.linalg.norm(diff))
    err = float(np.linalg.norm(diff - approx)) / denom if denom > 0 else 0.0
    return A.astype(np.float32), B.astype(np.float32), err


def validate_adapter_artifact(
    path: Path, cli_base: Optional[str], kind_hint: Optional[str] = None
) -> LoadedArtifact:
    """Validate a LoRA file (.npz/.json) or a full fine-tune diff artifact."""
    name = path.name.lower()
    if path.suffix.lower() == ".npz":
        try:
            with np.load(path, allow_pickle=False) as z:
                keys = set(z.files)
                raw_meta = bytes(np.asarray(z["meta_json"]).tobytes()) if "meta_json" in keys else b""
                meta = json.loads(raw_meta.decode("utf-8")) if raw_meta else {}
                arrays = {k: np.asarray(z[k]) for k in keys if k not in ("meta_json",)}
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise SchemaError(f"cannot read npz artifact {path.name}: {exc}") from exc
    else:
        obj = _load_json_artifact(path)
        if not isinstance(obj, dict):
            raise SchemaError("adapter JSON artifact must be an object")
        meta = {k: v for k, v in obj.items() if k not in ("A", "B", "W", "W_new", "diff", "W_base")}
        arrays = {}
        for k in ("A", "B", "W", "W_new", "diff", "W_base"):
            if k in obj:
                try:
                    arrays[k] = np.asarray(obj[k], dtype=np.float32)
                except (TypeError, ValueError) as exc:
                    raise SchemaError(f"array field {k} is malformed: {exc}") from exc

    qreason = detect_quant(path, meta)
    if qreason:
        raise QuantRejected(qreason)

    declared_base = meta.get("base_hash")
    declared_base = validate_base_hash(declared_base) if declared_base else None
    cli_base_norm = validate_base_hash(cli_base) if cli_base else None
    if cli_base_norm and declared_base and cli_base_norm != declared_base:
        raise BaseHashMismatch(
            f"base_hash mismatch: artifact declares {declared_base[:16]}… but --base is {cli_base_norm[:16]}…"
        )
    base_hash = cli_base_norm or declared_base
    if not base_hash:
        raise SchemaError("adapter artifact must declare base_hash (or pass --base)")

    kind = kind_hint or meta.get("kind") or ("lora" if "A" in arrays and "B" in arrays else None)
    if kind is None:
        if any(k in arrays for k in ("diff", "W_new", "W")):
            kind = "full_ft_diff"
        else:
            raise SchemaError("cannot determine artifact kind (expected lora or full_ft_diff)")

    if kind == "lora":
        if "A" not in arrays or "B" not in arrays:
            raise SchemaError("LoRA artifact requires A and B arrays")
        A = arrays["A"].astype(np.float32)
        B = arrays["B"].astype(np.float32)
        alpha_val = arrays.get("alpha", meta.get("alpha"))
        if alpha_val is None:
            alpha_f = float(A.shape[0]) if A.ndim == 2 else 1.0
        else:
            alpha_f = float(np.asarray(alpha_val).reshape(-1)[0])
        adapter_meta = {
            "kind": "lora",
            "base_hash": base_hash,
            "source": "lora_file",
            "domain": meta.get("domain"),
            "parent": meta.get("parent"),
            "owner": meta.get("owner"),
        }
        adapter = Adapter(A=A, B=B, alpha=alpha_f, meta=adapter_meta)
        return LoadedArtifact(
            kind="lora",
            base_hash=base_hash,
            artifact_sha256=sha256_file(path),
            artifact_name=path.name,
            adapter=adapter,
            validate_summary={
                "kind": "lora",
                "format": path.suffix.lstrip(".") or "json",
                "base_hash": base_hash,
                "opt_in": "n/a (model artifact)",
                "quant_check": "passed",
                "rank": adapter.rank,
                "alpha": adapter.alpha,
                "adapter_hash": adapter.hash,
            },
            meta=meta,
        )

    if kind == "full_ft_diff":
        model = TinyByteLM.from_base_hash(base_hash)
        rank = int(meta.get("rank", cli_rank_default()));
        if "diff" in arrays:
            diff = arrays["diff"].astype(np.float64)
        elif "W_new" in arrays:
            w_new = arrays["W_new"]
            if w_new.shape != model.W.shape:
                raise SchemaError(
                    f"W_new shape {w_new.shape} does not match base W {model.W.shape}"
                )
            diff = w_new.astype(np.float64) - model.W
        elif "W" in arrays:
            w_new = arrays["W"]
            if w_new.shape != model.W.shape:
                raise SchemaError(f"W shape {w_new.shape} does not match base W {model.W.shape}")
            diff = w_new.astype(np.float64) - model.W
        else:
            raise SchemaError("full_ft_diff artifact requires diff / W_new / W")
        A, B, fit_err = low_rank_fit(diff, rank)
        adapter_meta = {
            "kind": "lora",
            "base_hash": base_hash,
            "source": "full_ft_diff_low_rank_fit",
            "fit_rank": rank,
            "fit_rel_error": fit_err,
            "domain": meta.get("domain"),
        }
        adapter = Adapter(A=A, B=B, alpha=float(rank), meta=adapter_meta)
        return LoadedArtifact(
            kind="full_ft_diff",
            base_hash=base_hash,
            artifact_sha256=sha256_file(path),
            artifact_name=path.name,
            adapter=adapter,
            full_diff_fit={
                "rank": rank,
                "relative_fit_error": round(fit_err, 6),
                "source_shape": list(diff.shape),
                "torch_dtype": "float32",
            },
            validate_summary={
                "kind": "full_ft_diff",
                "format": path.suffix.lstrip(".") or "json",
                "base_hash": base_hash,
                "opt_in": "n/a (model artifact)",
                "quant_check": "passed",
                "diff_shape": list(diff.shape),
                "low_rank_fit_rank": rank,
                "low_rank_fit_rel_error": round(fit_err, 6),
            },
            meta=meta,
        )

    raise SchemaError(f"unsupported artifact kind: {kind!r}")


def cli_rank_default() -> int:
    return LORA_DEFAULTS["rank"]


def load_artifact(
    path: Path | str,
    base_hash: Optional[str] = None,
    opt_in: Optional[bool] = None,
    rank: Optional[int] = None,
) -> LoadedArtifact:
    """Detect input kind and run the validate stage.  Raises on hard rejects."""
    path = Path(path)
    if not path.exists() or not path.is_file():
        raise SchemaError(f"artifact not found: {path}")

    # Early quant check: GGUF magic or quantized filename before anything else.
    qreason = detect_quant(path, None)
    if qreason and (path.suffix.lower() in (".gguf",) or _QUANT_NAME_RE.search(path.name)):
        # A .jsonl named sample_q4.jsonl also gets caught here; that is intended.
        raise QuantRejected(qreason)

    suffix = path.suffix.lower()
    if suffix == ".jsonl":
        meta, rows = _parse_jsonl_lines(path)
        return validate_examples_artifact(path, base_hash, opt_in, meta, rows)
    if suffix in (".json", ".slice"):
        obj = _load_json_artifact(path)
        if isinstance(obj, dict) and obj.get("kind") == "capture_slice":
            return validate_capture_slice(path, obj, base_hash)
        if isinstance(obj, list):
            return validate_examples_artifact(path, base_hash, opt_in, None, obj)
        if isinstance(obj, dict) and ("examples" in obj or "rows" in obj or "meta" in obj):
            meta = obj.get("meta") if isinstance(obj.get("meta"), dict) else {
                k: v for k, v in obj.items() if k != "examples"
            }
            rows = obj.get("examples", obj.get("rows", []))
            return validate_examples_artifact(path, base_hash, opt_in, meta, rows)
        if isinstance(obj, dict) and (
            obj.get("kind") in ("lora", "full_ft_diff") or "prompt" not in obj and ("A" in obj or "diff" in obj or "W_new" in obj or "W" in obj)
        ):
            if rank is not None and isinstance(obj, dict):
                obj = dict(obj)
                obj["rank"] = int(rank)
                # rewrite via temp-free path: re-dispatch by constructing
                return _validate_adapter_obj(path, obj, base_hash, rank)
            return validate_adapter_artifact(path, base_hash)
        if isinstance(obj, dict) and "prompt" in obj:
            return validate_examples_artifact(path, base_hash, opt_in, None, [obj])
        raise SchemaError(f"unrecognized JSON artifact format: {path.name}")
    if suffix == ".npz":
        return validate_adapter_artifact(path, base_hash, kind_hint=None)
    # Unknown extension: try jsonl then json
    try:
        text = path.read_text(encoding="utf-8")
        stripped = text.lstrip()
        if stripped.startswith("{"):
            obj = json.loads(stripped)
        elif stripped.startswith("["):
            obj = json.loads(stripped)
        else:
            meta, rows = _parse_jsonl_lines(path)
            return validate_examples_artifact(path, base_hash, opt_in, meta, rows)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise SchemaError(f"unsupported artifact format: {path.name}")
    if isinstance(obj, dict) and obj.get("kind") == "capture_slice":
        return validate_capture_slice(path, obj, base_hash)
    if isinstance(obj, dict) and ("A" in obj or "diff" in obj or "W_new" in obj or "W" in obj):
        return validate_adapter_artifact(path, base_hash)
    if isinstance(obj, list):
        return validate_examples_artifact(path, base_hash, opt_in, None, obj)
    if isinstance(obj, dict) and "examples" in obj:
        meta = {k: v for k, v in obj.items() if k != "examples"}
        return validate_examples_artifact(path, base_hash, opt_in, meta, obj["examples"])
    raise SchemaError(f"unsupported artifact format: {path.name}")


def _validate_adapter_obj(path: Path, obj: dict, base_hash: Optional[str], rank: Optional[int]) -> LoadedArtifact:
    """Validate an in-memory adapter/diff JSON object (used when rank is overridden)."""
    # Delegate by temporarily overriding via direct logic
    kind = obj.get("kind") or ("lora" if "A" in obj and "B" in obj else "full_ft_diff")
    meta = {k: v for k, v in obj.items() if k not in ("A", "B", "W", "W_new", "diff", "W_base")}
    qreason = detect_quant(path, meta)
    if qreason:
        raise QuantRejected(qreason)
    declared_base = meta.get("base_hash")
    declared_base = validate_base_hash(declared_base) if declared_base else None
    cli_base_norm = validate_base_hash(base_hash) if base_hash else None
    if cli_base_norm and declared_base and cli_base_norm != declared_base:
        raise BaseHashMismatch("base_hash mismatch between artifact and --base")
    bh = cli_base_norm or declared_base
    if not bh:
        raise SchemaError("adapter artifact must declare base_hash (or pass --base)")
    if kind == "lora":
        A = np.asarray(obj["A"], dtype=np.float32)
        B = np.asarray(obj["B"], dtype=np.float32)
        alpha_f = float(obj.get("alpha", A.shape[0] if A.ndim == 2 else 1.0))
        adapter = Adapter(A=A, B=B, alpha=alpha_f, meta={"kind": "lora", "base_hash": bh, "source": "lora_file"})
        return LoadedArtifact(
            kind="lora", base_hash=bh, artifact_sha256=sha256_file(path), artifact_name=path.name,
            adapter=adapter,
            validate_summary={"kind": "lora", "base_hash": bh, "opt_in": "n/a (model artifact)",
                              "quant_check": "passed", "rank": adapter.rank, "alpha": adapter.alpha,
                              "adapter_hash": adapter.hash},
            meta=meta,
        )
    model = TinyByteLM.from_base_hash(bh)
    rr = int(rank or obj.get("rank", LORA_DEFAULTS["rank"]))
    if "diff" in obj:
        diff = np.asarray(obj["diff"], dtype=np.float64)
    else:
        w_new = np.asarray(obj.get("W_new", obj.get("W")), dtype=np.float64)
        if w_new.shape != model.W.shape:
            raise SchemaError(f"full fine-tune weights shape {w_new.shape} != base W {model.W.shape}")
        diff = w_new - model.W
    A, B, err = low_rank_fit(diff, rr)
    adapter = Adapter(A=A, B=B, alpha=float(rr), meta={"kind": "lora", "base_hash": bh, "source": "full_ft_diff_low_rank_fit", "fit_rank": rr, "fit_rel_error": err})
    return LoadedArtifact(
        kind="full_ft_diff", base_hash=bh, artifact_sha256=sha256_file(path), artifact_name=path.name,
        adapter=adapter,
        full_diff_fit={"rank": rr, "relative_fit_error": round(err, 6), "source_shape": list(diff.shape)},
        validate_summary={"kind": "full_ft_diff", "base_hash": bh, "opt_in": "n/a (model artifact)",
                          "quant_check": "passed", "diff_shape": list(diff.shape),
                          "low_rank_fit_rank": rr, "low_rank_fit_rel_error": round(err, 6)},
        meta=meta,
    )


# ---------------------------------------------------------------------------
# Verify stage
# ---------------------------------------------------------------------------


def verify_examples(examples: Sequence[dict]) -> Tuple[List[dict], Dict[str, Any]]:
    """Keep only examples with a passing verification field.  Payment never counts."""
    kept: List[dict] = []
    no_field = 0
    failed = 0
    paid_but_wrong = 0
    for ex in examples:
        v = ex.get("verification")
        passed = False
        if isinstance(v, dict):
            passed = v.get("passed") is True or v.get("ok") is True
        elif v is True:
            passed = True
        has_payment = bool(ex.get("has_payment")) or (
            "payment" in ex and ex.get("payment") is not None
        )
        if passed:
            kept.append(ex)
        else:
            if v is None:
                no_field += 1
            else:
                failed += 1
            if has_payment:
                paid_but_wrong += 1
    summary = {
        "input": len(examples),
        "kept": len(kept),
        "dropped_unverified": no_field,
        "dropped_failed_verification": failed,
        "paid_but_wrong_dropped": paid_but_wrong,
        "rule": "only verification.passed == true enters training; payment/paid receipts never count",
    }
    return kept, summary


# ---------------------------------------------------------------------------
# Manifest construction
# ---------------------------------------------------------------------------


def make_expert_id(base_hash: str, domain: str, adapter_hash_hex: str) -> str:
    return "exp_" + sha256_hex(
        canonical_json({"base_hash": base_hash, "domain": domain, "adapter_hash": adapter_hash_hex})
    )[:16]


def build_manifest(
    *,
    expert_id: str,
    adapter_hash_hex: str,
    base_hash: str,
    domain: str,
    owner: str,
    parent: Optional[str],
    eval_report: dict,
    fingerprint: dict,
    lineage: List[str],
    artifact_name: str,
    artifact_sha256: str,
    artifact_kind: str,
    train_info: dict,
) -> dict:
    unsigned = {
        "schema": MANIFEST_SCHEMA,
        "expert_id": expert_id,
        "adapter_hash": adapter_hash_hex,
        "base_hash": base_hash,
        "parent": parent,
        "owner": owner,
        "domain": domain,
        "eval_report": eval_report,
        "fingerprint": fingerprint,
        "lineage": lineage,
        "artifact": {
            "name": artifact_name,
            "sha256": artifact_sha256,
            "kind": artifact_kind,
        },
        "train": train_info,
        "trust": {
            "bootstrap": True,
            "verified_calls": 0,
            "ema_verified_correct": 0.0,
            "note": "trust is updated only by verified-correct receipts (SPEC §6); ingestion does not raise trust",
        },
        "promotion": {
            "status": "staged",
            "finalized": False,
            "slot": None,
            "finality": "mock",
        },
        "created_at": now_iso(),
    }
    return sign_manifest(unsigned)


# ---------------------------------------------------------------------------
# Pipeline: add_expert
# ---------------------------------------------------------------------------


def add_expert(
    artifact_path: Path | str,
    base: Optional[str] = None,
    domain: Optional[str] = None,
    *,
    owner: str = "did:holo:dev",
    home: Optional[Path | str] = None,
    opt_in: Optional[bool] = None,
    rank: Optional[int] = None,
    alpha: Optional[float] = None,
    steps: int = LORA_DEFAULTS["steps"],
    lr: float = LORA_DEFAULTS["lr"],
    weight_decay: float = LORA_DEFAULTS["weight_decay"],
    seed: int = LORA_DEFAULTS["seed"],
    arm: str = "lora",
    parent: Optional[str] = None,
    promote: bool = True,
    slot: Optional[int] = None,
    max_drift: float = MAX_DRIFT,
    require_improvement: bool = True,
) -> Dict[str, Any]:
    """Run the full validate->verify->train->eval->fingerprint->manifest->serve pipeline.

    Returns a result dict {job, expert_id, manifest, manifest_hash, adapter_hash,
    eval_report, stages}.  Raises an IngestError subclass on any hard rejection or
    failed gate; the failed job is persisted (with stage events, no raw text).
    """
    if not domain or not isinstance(domain, str):
        raise IngestError("domain is required")
    started = now_iso()
    t_start = time.perf_counter()
    job_id = "job_" + hashlib.sha256(f"{now_iso()}:{artifact_path}:{domain}".encode()).hexdigest()[:16]
    job: Dict[str, Any] = {
        "job_id": job_id,
        "kind": "expert_add",
        "artifact_name": Path(artifact_path).name,
        "base_hash": base,
        "domain": domain,
        "owner": owner,
        "status": "running",
        "stages": [],
        "started_at": started,
    }
    store = SwarmStore(home)

    def stage(name: str, fn):
        t0 = time.perf_counter()
        try:
            summary = fn()
            job["stages"].append(
                {"stage": name, "ok": True, "ms": _elapsed_ms(t0), "summary": summary}
            )
            return summary
        except IngestError as exc:
            job["stages"].append(
                {
                    "stage": name,
                    "ok": False,
                    "ms": _elapsed_ms(t0),
                    "error": {"type": type(exc).__name__, "message": str(exc)},
                }
            )
            job["status"] = "failed"
            job["failed_stage"] = name
            job["finished_at"] = now_iso()
            job["total_ms"] = _elapsed_ms(t_start)
            store.save_job(job)
            raise

    try:
        # ---------------- 1. validate ----------------
        loaded_box: Dict[str, LoadedArtifact] = {}

        def _validate_store():
            loaded = load_artifact(artifact_path, base_hash=base, opt_in=opt_in, rank=rank)
            loaded_box["a"] = loaded
            return {
                **loaded.validate_summary,
                "artifact_name": loaded.artifact_name,
                "artifact_sha256": loaded.artifact_sha256,
                "detected_kind": loaded.kind,
            }

        v_summary = stage("validate", _validate_store)
        loaded = loaded_box["a"]
        job["base_hash"] = loaded.base_hash

        # ---------------- 2. verify ----------------
        def _verify():
            if loaded.kind == "examples":
                kept, vsum = verify_examples(loaded.examples)
                if not kept:
                    raise IngestError(
                        "no example passed verification; refusing to train on paid-but-unverified data"
                    )
                # Replace examples with verified subset (drop unverified before training).
                loaded.examples = kept
                return vsum
            return {
                "applicable": False,
                "note": "pre-trained LoRA / full-diff artifact: per-example verification not applicable",
                "kept": None,
            }

        verify_summary = stage("verify", _verify)

        # ---------------- 3. train ----------------
        def _train():
            if loaded.kind == "examples":
                tr, ho = split_examples(loaded.examples)
                loaded.meta["_split"] = (tr, ho)
                adapter, info = train_lora(
                    TinyByteLM.from_base_hash(loaded.base_hash),
                    tr,
                    rank=rank if rank is not None else LORA_DEFAULTS["rank"],
                    alpha=alpha,
                    steps=steps,
                    lr=lr,
                    weight_decay=weight_decay,
                    seed=seed,
                    arm=arm,
                )
                loaded.adapter = adapter
                info["n_held_out"] = len(ho)
                return info
            assert loaded.adapter is not None
            if loaded.kind == "full_ft_diff":
                fit = loaded.full_diff_fit or {}
                return {
                    "method": "full_ft_diff_low_rank_fit",
                    "skipped_training": True,
                    "arm": arm,
                    "rank": fit.get("rank"),
                    "relative_fit_error": fit.get("relative_fit_error"),
                    "n_train": None,
                }
            return {
                "method": "lora_file",
                "skipped_training": True,
                "arm": arm,
                "rank": loaded.adapter.rank,
                "alpha": loaded.adapter.alpha,
                "n_train": None,
            }

        train_summary = stage("train", _train)
        assert loaded.adapter is not None
        adapter = loaded.adapter

        # ---------------- 4. eval ----------------
        def _eval():
            model = TinyByteLM.from_base_hash(loaded.base_hash)
            ho = loaded.meta.get("_split", (None, None))[1] if loaded.kind == "examples" else None
            if ho is None and loaded.kind != "examples":
                report = evaluate(model, adapter, held_out=None, max_drift=max_drift)
            else:
                report = evaluate(
                    model,
                    adapter,
                    held_out=ho,
                    max_drift=max_drift,
                    require_improvement=require_improvement,
                )
            if not report["passed"]:
                failed_gates = [k for k, v in report["gates"].items() if not v]
                raise EvalGateFailed(
                    "eval gate failed: " + ", ".join(failed_gates), report=report
                )
            return report

        try:
            eval_report = stage("eval", _eval)
        except EvalGateFailed as exc:
            if exc.report:
                job["stages"][-1]["eval_report"] = exc.report
                store.save_job(job)
            raise

        # ---------------- 5. fingerprint ----------------
        def _fingerprint():
            fp = compute_fingerprint(adapter.A, adapter.B)
            fp["adapter_hash"] = adapter.hash
            return fp

        fingerprint = stage("fingerprint", _fingerprint)

        # ---------------- 6. manifest ----------------
        def _manifest():
            expert_id = make_expert_id(loaded.base_hash, domain, adapter.hash)
            store.save_adapter(adapter)
            # Parent defaults to the active expert in the same domain at add time.
            existing_active = None
            if parent is None:
                try:
                    binding = store.resolve_binding(domain)
                    existing_active = binding["expert_id"] if binding else None
                except Exception:
                    existing_active = None
            parent_resolved = parent if parent is not None else existing_active
            lineage = []
            if parent_resolved:
                try:
                    pman = store.load_manifest(parent_resolved)
                    lineage = list(pman.get("lineage", []))
                    if parent_resolved not in lineage:
                        lineage.append(parent_resolved)
                except NotFound:
                    lineage = [parent_resolved]
            else:
                lineage = []
            manifest = build_manifest(
                expert_id=expert_id,
                adapter_hash_hex=adapter.hash,
                base_hash=loaded.base_hash,
                domain=domain,
                owner=owner,
                parent=parent_resolved,
                eval_report=eval_report,
                fingerprint=fingerprint,
                lineage=lineage,
                artifact_name=loaded.artifact_name,
                artifact_sha256=loaded.artifact_sha256,
                artifact_kind=loaded.kind,
                train_info=train_summary,
            )
            store.save_manifest(manifest)
            store.register_expert(manifest, job_id)
            promoted_slot = None
            if promote:
                manifest = store.promote(expert_id, slot=slot)
                promoted_slot = manifest["promotion"]["slot"]
            return {
                "expert_id": expert_id,
                "manifest_hash": manifest["manifest_hash"],
                "adapter_hash": adapter.hash,
                "base_hash": loaded.base_hash,
                "domain": domain,
                "owner": owner,
                "parent": parent_resolved,
                "lineage": lineage,
                "promotion": manifest["promotion"],
                "promoted": bool(promote),
                "promotion_slot": promoted_slot,
                "manifest_path": str(store.manifest_path(expert_id)),
                "adapter_path": str(store.adapter_path(adapter.hash)),
                "signature_key": manifest["signature"]["key"],
                "signature_mock": manifest["signature"].get("mock", True),
            }

        manifest_summary = stage("manifest", _manifest)

        # ---------------- 7. serve (pin check) ----------------
        def _serve():
            if not manifest_summary["promoted"]:
                return {
                    "pinned": False,
                    "note": "staged manifest not promoted; not eligible to serve",
                }
            session = ServeSession(store, domain, slot=manifest_summary["promotion_slot"])
            receipt = session.finish({"check": "manifest_pinning"})
            if (
                receipt["manifest_hash"] != manifest_summary["manifest_hash"]
                or receipt["expert_id"] != manifest_summary["expert_id"]
            ):
                raise IngestError("serve pinning check failed: session pinned a different manifest")
            return {
                "pinned": True,
                "domain": domain,
                "pinned_expert_id": receipt["expert_id"],
                "manifest_hash": receipt["manifest_hash"],
                "slot": receipt["slot"],
                "pinning": "request pins manifest at start; promotions affect new requests only",
            }

        serve_summary = stage("serve", _serve)

        manifest = store.load_manifest(manifest_summary["expert_id"])
        job["status"] = "succeeded"
        job["expert_id"] = manifest_summary["expert_id"]
        job["manifest_hash"] = manifest["manifest_hash"]
        job["adapter_hash"] = manifest["adapter_hash"]
        job["finished_at"] = now_iso()
        job["total_ms"] = _elapsed_ms(t_start)
        store.save_job(job)
        return {
            "job": job,
            "job_id": job_id,
            "expert_id": manifest["expert_id"],
            "adapter_hash": manifest["adapter_hash"],
            "base_hash": manifest["base_hash"],
            "domain": domain,
            "manifest": manifest,
            "manifest_hash": manifest["manifest_hash"],
            "eval_report": eval_report,
            "verify": verify_summary,
            "train": train_summary,
            "stages": job["stages"],
            "promotion_slot": manifest_summary["promotion_slot"],
            "promoted": manifest_summary["promoted"],
        }
    except IngestError:
        raise
    except Exception as exc:  # persist unexpected failures honestly, then re-raise
        job["status"] = "failed"
        job["error"] = {"type": type(exc).__name__, "message": str(exc)}
        job["finished_at"] = now_iso()
        job["total_ms"] = _elapsed_ms(t_start)
        store.save_job(job)
        raise


# ---------------------------------------------------------------------------
# Status / pull / promote helpers
# ---------------------------------------------------------------------------


def expert_status(expert_or_job_id: str, home: Optional[Path | str] = None) -> Dict[str, Any]:
    store = SwarmStore(home)
    expert_id = expert_or_job_id
    job = None
    if expert_or_job_id.startswith("job_"):
        job = store.load_job(expert_or_job_id)
        if not job.get("expert_id"):
            return {"found": False, "job": job, "error": "job has no expert (failed or in-flight)"}
        expert_id = job["expert_id"]
    try:
        manifest = store.load_manifest(expert_id)
    except NotFound:
        # Maybe it was registered but manifest missing -> honest not found
        return {"found": False, "error": f"expert not found: {expert_or_job_id}"}
    domain = manifest["domain"]
    active = store.resolve_active(domain)
    binding = store.resolve_binding(domain)
    active_expert = binding["expert_id"] if binding else None
    ev = manifest.get("eval_report", {})
    return {
        "found": True,
        "expert_id": manifest["expert_id"],
        "domain": domain,
        "owner": manifest["owner"],
        "base_hash": manifest["base_hash"],
        "adapter_hash": manifest["adapter_hash"],
        "parent": manifest.get("parent"),
        "lineage": manifest.get("lineage", []),
        "manifest_hash": manifest["manifest_hash"],
        "signature": {
            "alg": manifest["signature"]["alg"],
            "key": manifest["signature"]["key"],
            "verified": verify_manifest(manifest),
            "mock": manifest["signature"].get("mock", True),
        },
        "promotion": manifest.get("promotion"),
        "is_active": active_expert == expert_id,
        "active_expert_for_domain": active_expert,
        "eval": {
            "passed": ev.get("passed"),
            "gates": ev.get("gates"),
            "held_out": ev.get("held_out"),
            "canary": ev.get("canary"),
            "drift": ev.get("drift"),
        },
        "fingerprint": {
            "method": manifest.get("fingerprint", {}).get("method"),
            "hash": manifest.get("fingerprint", {}).get("hash"),
            "dim": manifest.get("fingerprint", {}).get("dim"),
        },
        "train": manifest.get("train"),
        "trust": manifest.get("trust"),
        "created_at": manifest.get("created_at"),
        "manifest": manifest,
        "job": job,
    }


def promote_expert(
    expert_id: str, slot: Optional[int] = None, home: Optional[Path | str] = None
) -> Dict[str, Any]:
    store = SwarmStore(home)
    manifest = store.promote(expert_id, slot=slot)
    return {
        "expert_id": expert_id,
        "domain": manifest["domain"],
        "manifest_hash": manifest["manifest_hash"],
        "adapter_hash": manifest["adapter_hash"],
        "promotion": manifest["promotion"],
        "signature_verified": verify_manifest(manifest),
    }


def pull_expert(
    expert_id: str,
    slot: Optional[int] = None,
    home: Optional[Path | str] = None,
) -> Dict[str, Any]:
    """Pull a promoted manifest + adapter into the local pulled cache.

    Verifies: promotion exists and is finalized at a slot <= requested slot,
    manifest signature + hash, adapter tensor hash.  Unpromoted manifests are
    rejected (not eligible to serve).
    """
    store = SwarmStore(home)
    manifest = store.load_manifest(expert_id)  # verifies signature/hash
    promo = manifest.get("promotion", {})
    if promo.get("status") != "promoted" or not promo.get("finalized") or promo.get("slot") is None:
        raise IngestError(
            f"expert {expert_id} is not promoted at a finalized slot; pull refused"
        )
    promo_slot = int(promo["slot"])
    if slot is not None and int(slot) < promo_slot:
        raise IngestError(
            f"expert {expert_id} was promoted at slot {promo_slot}, not eligible at slot {slot}"
        )
    adapter = store.load_adapter(manifest["adapter_hash"])
    # Recompute adapter hash from tensors (store.load_adapter already checks).
    if adapter.hash != manifest["adapter_hash"]:
        raise SchemaError("pulled adapter hash does not match manifest")

    out_dir = store.home / "pulled" / expert_id
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True))
    save_adapter(out_dir / "adapter.npz", adapter)
    receipt = {
        "expert_id": expert_id,
        "domain": manifest["domain"],
        "base_hash": manifest["base_hash"],
        "adapter_hash": manifest["adapter_hash"],
        "manifest_hash": manifest["manifest_hash"],
        "promotion_slot": promo_slot,
        "slot_checked": slot,
        "manifest_signature_verified": True,
        "adapter_hash_verified": True,
        "pulled_dir": str(out_dir),
        "files": {
            "manifest": str(out_dir / "manifest.json"),
            "adapter": str(out_dir / "adapter.npz"),
        },
        "bytes": {
            "manifest": (out_dir / "manifest.json").stat().st_size,
            "adapter": (out_dir / "adapter.npz").stat().st_size,
        },
        "pulled_at": now_iso(),
    }
    (out_dir / "pull_receipt.json").write_text(json.dumps(receipt, indent=2, sort_keys=True))
    return receipt


__all__ = [
    "Adapter",
    "BaseHashMismatch",
    "DEMO_BASE_HASH",
    "EvalGateFailed",
    "IngestError",
    "LORA_DEFAULTS",
    "MAX_DRIFT",
    "MANIFEST_SCHEMA",
    "NotFound",
    "OptInRequired",
    "QuantRejected",
    "SchemaError",
    "ServeSession",
    "SignatureError",
    "SwarmStore",
    "TinyByteLM",
    "add_expert",
    "adapter_hash",
    "canary_examples",
    "compute_fingerprint",
    "evaluate",
    "expert_status",
    "load_adapter",
    "load_artifact",
    "load_signing_key",
    "low_rank_fit",
    "make_expert_id",
    "manifest_hash",
    "promote_expert",
    "public_key_hex",
    "pull_expert",
    "reference_probes",
    "save_adapter",
    "sign_capture_slice",
    "sign_manifest",
    "split_examples",
    "strip_pii",
    "train_lora",
    "validate_base_hash",
    "verify_capture_slice",
    "verify_examples",
    "verify_manifest",
]
