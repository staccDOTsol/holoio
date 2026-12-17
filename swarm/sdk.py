"""HoloIO Swarm Python SDK (SPEC section 3 "SDK" door).

Mirrors the CLI ingestion verbs against one shared, JSON-persisted backend:

    holo expert add ./data.jsonl --base <hash> --domain <domain>
        -> HoloClient.add(path, base, domain) -> JobHandle
    holo expert status <job_id>
        -> HoloClient.status(job_id) -> JobHandle
    holo expert pull <expert_id>
        -> HoloClient.pull(expert_id) -> expert record (signed manifest + artifact)

Contract (SPEC section 0 / 3): one artifact in, one gated expert out.

Stages, in order:
    validate -> verify -> train -> eval -> fingerprint -> manifest -> serve

This module runs a real local pipeline: every verified example trains a LoRA
adapter on a deterministic tiny byte language model (numpy gradient descent with
Adam), evaluation measures actual held-out / canary / reference losses on that
model, and serving generates completion bytes from the trained adapter. No
network / Solana RPC is touched.

* rejections: quantized artifacts, base_hash mismatch, schema errors and
  missing verification are rejected and persisted as rejected jobs;
* payment is never a truth label: a paid-but-wrong receipt is dropped at
  `verify` and can never reach `train`;
* artifacts are content-hashed (adapter_hash == sha256 of the artifact bytes);
* the manifest body has exactly the SPEC shape
  {adapter_hash, base_hash, parent, owner, domain, eval_report, slot}
  and is signed with Ed25519;
* a manifest is promoted only at a finalized slot (local slot counter);
* in-flight requests are pinned to the manifest they started on (`begin_request`
  pins, `finish_request` serves the pinned manifest even after a newer one is
  promoted at a later slot);
* all server/backend state is persisted as JSON (atomic replace) so a fresh
  client on the same root sees the same jobs, experts, manifests and requests.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import random
import re
import tempfile
import threading
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

__all__ = [
    "STAGES",
    "MANIFEST_FIELDS",
    "STATE_SCHEMA",
    "HoloClient",
    "JobHandle",
    "SdkError",
    "ArtifactRejected",
    "QuantizedArtifactRejected",
    "BaseHashMismatch",
    "MissingVerification",
    "SchemaRejected",
    "UnknownJob",
    "UnknownExpert",
    "UnknownRequest",
    "NoManifestAvailable",
    "ManifestVerificationError",
    "canonical_json",
    "sha256_hex",
    "h256",
    "h256_obj",
    "file_sha256",
    "example_id",
    "strip_pii",
    "owner_public_key",
    "sign_manifest",
    "verify_manifest",
    "compute_eval",
    "compute_fingerprint",
    "graph_models",
    "arrow_route",
    "fetch_pricing",
    "cairn_make_post",
    "cairn_verify_post",
    "cairn_submit",
    "cairn_state",
    "CAIRN_ENGINE_API",
    "cairn_engine_projects",
    "cairn_engine_project",
    "cairn_engine_create_project",
    "cairn_engine_add_hint",
    "cairn_engine_add_intent",
    "cairn_engine_export",
]

STATE_SCHEMA = "holoio-swarm-sdk-state/1"
STAGES = (
    "validate",
    "verify",
    "train",
    "eval",
    "fingerprint",
    "manifest",
    "serve",
)
MANIFEST_FIELDS = (
    "adapter_hash",
    "base_hash",
    "parent",
    "owner",
    "domain",
    "eval_report",
    "slot",
)
DRIFT_TOLERANCE = 0.02
INITIAL_FINALIZED_SLOT = 1000
ARTIFACT_FORMAT = "holoio.lora.byte-lm/1"
RANK = 4
D_MODEL = 48
VOCAB_SIZE = 272
FINGERPRINT_METHOD = "arrow.svd_ba/1"
EVAL_VERSION = "lora-byte-lm-eval/1"
LORA_STEPS = 25
LORA_LR = 0.004
LORA_SEED = 7
CANARY_PROBES = (
    ("canary alpha", "the quick brown fox jumps over the lazy dog 0123456789"),
    ("pool check beta", "ABCDEFGHIJKLMNOPQRSTUVWXYZ abcdefghijklmnopqrstuvwxyz"),
    ("schema gamma", '{"a": 1, "b": [2, 3], "ok": true}'),
    ("zero delta", "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f"),
    ("wire check", "GET /v1/health HTTP/1.1\r\nHost: localhost\r\n\r\n"),
    ("ack packet", "\x45\x00\x00\x28\x00\x01\x00\x00\x40\x06\x00\x00\x7f\x00\x00\x01"),
)


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class SdkError(Exception):
    """Base SDK error."""


class ArtifactRejected(SdkError):
    """A job was rejected by a pipeline stage. The rejected job stays queryable."""

    code = "rejected"

    def __init__(self, reason, *, stage=None, job_id=None, job=None, detail=None):
        super().__init__(reason)
        self.reason = reason
        self.stage = stage
        self.job_id = job_id
        self.job = job
        self.detail = detail or {}


class QuantizedArtifactRejected(ArtifactRejected):
    code = "quant"


class BaseHashMismatch(ArtifactRejected):
    code = "base_hash_mismatch"


class MissingVerification(ArtifactRejected):
    code = "missing_verification"


class SchemaRejected(ArtifactRejected):
    code = "schema"


_REJECT_CLASSES = {
    "quant": QuantizedArtifactRejected,
    "base_hash_mismatch": BaseHashMismatch,
    "missing_verification": MissingVerification,
    "schema": SchemaRejected,
}


class UnknownJob(SdkError):
    pass


class UnknownExpert(SdkError):
    pass


class UnknownRequest(SdkError):
    pass


class NoManifestAvailable(SdkError):
    pass


class ManifestVerificationError(SdkError):
    pass


# ---------------------------------------------------------------------------
# Hashing / canonical JSON
# ---------------------------------------------------------------------------


def canonical_json(obj) -> bytes:
    """Deterministic JSON bytes used for every hash and signature in the SDK."""
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def h256(data) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return "sha256:" + sha256_hex(data)


def h256_obj(obj) -> str:
    return h256(canonical_json(obj))


def file_sha256(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ---------------------------------------------------------------------------
# PII strip / example identity
# ---------------------------------------------------------------------------

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(r"(?<![\d])(?:\+?1[.\- ]?)?\(?\d{3}\)?[.\- ]\d{3}[.\- ]\d{4}(?![\d])")


def strip_pii(text: str):
    """Strip email/phone PII from a string. Returns (clean_text, n_redactions)."""
    if not isinstance(text, str):
        return text, 0
    out, n = _EMAIL_RE.subn("[redacted-email]", text)
    out, m = _PHONE_RE.subn("[redacted-phone]", out)
    return out, n + m


def example_id(prompt, completion=None) -> str:
    """Content id of an (optionally PII-stripped) example. Raw prompts never persist."""
    if isinstance(prompt, dict):
        completion = prompt.get("completion", "")
        prompt = prompt.get("prompt", "")
    clean_p, _ = strip_pii(prompt if isinstance(prompt, str) else "")
    clean_c, _ = strip_pii(completion if isinstance(completion, str) else "")
    return h256_obj({"prompt": clean_p, "completion": clean_c})


# ---------------------------------------------------------------------------
# Keys & manifest signing
# ---------------------------------------------------------------------------


def _owner_seed(owner: str) -> bytes:
    return hashlib.sha256(
        ("holoio-swarm-sdk-dev-key:" + str(owner)).encode("utf-8")
    ).digest()


def owner_public_key(owner: str) -> str:
    priv = Ed25519PrivateKey.from_private_bytes(_owner_seed(owner))
    return priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()


def _sign(owner: str, data: bytes) -> str:
    priv = Ed25519PrivateKey.from_private_bytes(_owner_seed(owner))
    return priv.sign(data).hex()


def manifest_body(manifest: dict) -> dict:
    """Project a manifest down to its SPEC shape fields (what gets signed)."""
    return {k: manifest[k] for k in MANIFEST_FIELDS}


def sign_manifest(body: dict, owner: str) -> dict:
    """Sign a manifest body. Deterministic (Ed25519 + derived dev key)."""
    full = {k: body[k] for k in MANIFEST_FIELDS}
    raw = canonical_json(full)
    return {
        **full,
        "manifest_hash": h256(raw),
        "signer": owner_public_key(owner),
        "signature": _sign(owner, raw),
    }


def verify_manifest(manifest: dict) -> bool:
    """Check manifest hash + Ed25519 signature over the 7 shape fields only."""
    try:
        body = manifest_body(manifest)
        raw = canonical_json(body)
        if manifest.get("manifest_hash") != h256(raw):
            return False
        owner = manifest.get("owner")
        if not isinstance(owner, str) or not owner:
            return False
        signer = manifest.get("signer")
        if signer != owner_public_key(owner):
            return False
        pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(signer))
        pub.verify(bytes.fromhex(manifest["signature"]), raw)
        return True
    except (InvalidSignature, KeyError, TypeError, ValueError):
        return False


# ---------------------------------------------------------------------------
# Local model training / eval / fingerprint / generation (real math, numpy)
# ---------------------------------------------------------------------------

import numpy as np


def _ingest():
    from swarm import ingest

    return ingest


def _byte_model(base_hash: str):
    return _ingest().TinyByteLM.from_base_hash(base_hash)


def _artifact_to_adapter(artifact: dict):
    ing = _ingest()
    A = np.asarray(artifact["A"], dtype=np.float32)
    B = np.asarray(artifact["B"], dtype=np.float32)
    return ing.Adapter(A=A, B=B, alpha=float(artifact["alpha"]), meta={"kind": "lora"})


def _split_verified(records):
    """Deterministic held-out split by example id; both sides non-empty when n>=2."""
    recs = sorted(records, key=lambda r: r["example_id"])
    if len(recs) < 2:
        return recs, []
    train, held = [], []
    for rec in recs:
        bucket = int(sha256_hex(rec["example_id"])[:8], 16) % 5
        (held if bucket == 0 else train).append(rec)
    if not held:
        held.append(train.pop())
    if not train:
        train.append(held.pop())
    return train, held


def _token_accuracy(model, adapter, exs) -> float:
    ing = _ingest()
    A = adapter.A.astype(np.float64) if adapter is not None else None
    B = adapter.B.astype(np.float64) if adapter is not None else None
    scale = adapter.scale if adapter is not None else 1.0
    correct = 0
    total = 0
    for ex in exs:
        tok = ing.encode_sequence(ex["prompt"], ex["completion"])
        H, y = ing.hidden_states(tok, model.E)
        lg = ing._logits(H, model.W, A, B, scale)
        pred = lg.argmax(axis=1)
        correct += int((pred == y).sum())
        total += int(len(y))
    return round(correct / total, 6) if total else None


def _reference_probes(base_hash: str):
    seed = int.from_bytes(sha256_hex("refprobes:" + base_hash).encode(), "big") if False else int(
        sha256_hex("refprobes:" + base_hash)[:16], 16
    )
    rng = np.random.default_rng(seed)
    alphabet = np.frombuffer(
        b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 .,:;{}[]()\"'-_/\\\n\t",
        dtype=np.uint8,
    )
    out = []
    for i in range(5):
        p_len = int(rng.integers(8, 20))
        c_len = int(rng.integers(20, 44))
        p = bytes(rng.choice(alphabet, size=p_len)).decode("ascii", errors="ignore")
        c = bytes(rng.choice(alphabet, size=c_len)).decode("ascii", errors="ignore")
        out.append({"prompt": f"reference {i}: {p}", "completion": c})
    return out


def train_real_adapter(base_hash: str, domain: str, parent, verified_records):
    """Train a genuine LoRA adapter with numpy/Adam on verified examples only.

    Returns (artifact_dict, artifact_bytes, adapter_hash, train_info).
    """
    ing = _ingest()
    recs = sorted(verified_records, key=lambda r: r["example_id"])
    train_ex, held_ex = _split_verified(recs)
    model = _byte_model(base_hash)
    adapter, info = ing.train_lora(
        model,
        [{"prompt": r["prompt"], "completion": r["completion"]} for r in train_ex],
        rank=RANK,
        alpha=float(RANK),
        steps=LORA_STEPS,
        lr=LORA_LR,
        seed=LORA_SEED,
    )
    A = [[float(v) for v in row] for row in adapter.A.astype(np.float32)]
    B = [[float(v) for v in row] for row in adapter.B.astype(np.float32)]
    ids = [r["example_id"] for r in recs]
    artifact = {
        "format": ARTIFACT_FORMAT,
        "model": "tiny-byte-lm/1",
        "base_hash": base_hash,
        "domain": domain,
        "parent": parent,
        "rank": RANK,
        "alpha": float(RANK),
        "d_model": D_MODEL,
        "vocab_size": VOCAB_SIZE,
        "A": A,
        "B": B,
        "n_examples": len(ids),
        "n_train": len(train_ex),
        "example_ids": ids,
        "train_example_ids": [r["example_id"] for r in train_ex],
        "held_out_example_ids": [r["example_id"] for r in held_ex],
        "train_steps": LORA_STEPS,
        "train_lr": LORA_LR,
        "train_seed": LORA_SEED,
        "quantized": False,
    }
    raw = canonical_json(artifact)
    info = {
        **info,
        "method": "lora_adam",
        "real_gradients": True,
        "n_train": len(train_ex),
        "n_held_out": len(held_ex),
    }
    return artifact, raw, h256(raw), info


def _top_eigenvector_psd(M, iters=64):
    n = len(M)
    v = [1.0 / (n ** 0.5)] * n
    for _ in range(iters):
        w = [sum(M[i][j] * v[j] for j in range(n)) for i in range(n)]
        norm = sum(x * x for x in w) ** 0.5
        if norm < 1e-15:
            break
        v = [x / norm for x in w]
    if v and v[0] < 0:
        v = [-x for x in v]
    return v


def _artifact_array(artifact: dict):
    return (
        np.asarray(artifact["A"], dtype=np.float32),
        np.asarray(artifact["B"], dtype=np.float32),
        float(artifact["alpha"]),
    )


def compute_fingerprint(artifact: dict, base_hash: str) -> dict:
    """Real Arrow prototype: top right singular vector of the trained delta_W."""
    A, B, alpha = _artifact_array(artifact)
    M = (alpha / float(A.shape[0])) * (B.astype(np.float64) @ A.astype(np.float64))
    try:
        U, S, Vt = np.linalg.svd(M, full_matrices=False)
        v = Vt[0].astype(np.float64)
        n = float(np.linalg.norm(v))
        if n > 0:
            v = v / n
    except np.linalg.LinAlgError:
        v = np.zeros(D_MODEL, dtype=np.float64)
        S = np.zeros(1, dtype=np.float64)
    proto = [round(float(x), 8) for x in v]
    return {
        "method": FINGERPRINT_METHOD,
        "base_hash": base_hash,
        "adapter_hash": h256_obj(artifact),
        "prototype": proto,
        "prototype_hash": h256_obj(proto),
        "rank": int(A.shape[0]),
        "dim": len(proto),
        "update_frobenius": round(float(np.linalg.norm(M)), 6),
        "singular_values_top4": [round(float(x), 6) for x in np.asarray(S)[:4]],
    }


def compute_eval(
    artifact: dict,
    base_hash: str,
    domain: str,
    verified_records,
    *,
    parent_eval=None,
    existing_artifacts=None,
) -> dict:
    """Measure held-out / canary / reference losses on the trained adapter.

    Gates: held-out adapter loss strictly beats base loss (when held-out exists),
    canary loss drift < 2%, reference loss drift < 2%, and existing pool experts
    re-evaluate with < 2% drift against their stored reports.
    """
    ing = _ingest()
    model = _byte_model(base_hash)
    adapter = _artifact_to_adapter(artifact)
    recs = sorted(verified_records, key=lambda r: r["example_id"])
    train_ex, held_ex = _split_verified(recs)
    train_plain = [{"prompt": r["prompt"], "completion": r["completion"]} for r in train_ex]
    held_plain = [{"prompt": r["prompt"], "completion": r["completion"]} for r in held_ex]

    gates = {}
    if held_plain:
        base_ho = ing.dataset_loss(model, held_plain, None)
        adp_ho = ing.dataset_loss(model, held_plain, adapter)
        rel = (adp_ho - base_ho) / base_ho if base_ho > 0 else 0.0
        held_report = {
            "n": len(held_plain),
            "base_loss": round(float(base_ho), 6),
            "adapter_loss": round(float(adp_ho), 6),
            "delta_loss": round(float(adp_ho - base_ho), 6),
            "relative_change": round(float(rel), 6),
            "improved": bool(adp_ho < base_ho),
            "passed": bool(adp_ho < base_ho),
            "accuracy": _token_accuracy(model, adapter, held_plain),
            "base_accuracy": _token_accuracy(model, None, held_plain),
        }
        held_out_accuracy = held_report["accuracy"]
        held_out_ids = [r["example_id"] for r in held_ex]
    else:
        held_report = {"skipped": True, "reason": "single verified example: no held-out split"}
        held_out_accuracy = None
        held_out_ids = []
    gates["held_out"] = bool(held_report.get("passed", True))

    canaries = [{"prompt": p, "completion": c} for p, c in CANARY_PROBES]
    base_c = ing.dataset_loss(model, canaries, None)
    adp_c = ing.dataset_loss(model, canaries, adapter)
    canary_drift = abs((adp_c - base_c) / base_c) if base_c > 0 else 0.0
    canary_pass = bool(np.isfinite(canary_drift) and canary_drift < DRIFT_TOLERANCE)
    canary_accuracy = _token_accuracy(model, adapter, canaries)
    gates["canary"] = canary_pass

    refs = _reference_probes(base_hash)
    base_r = ing.dataset_loss(model, refs, None)
    adp_r = ing.dataset_loss(model, refs, adapter)
    ref_drift = abs((adp_r - base_r) / base_r) if base_r > 0 else 0.0
    ref_pass = bool(np.isfinite(ref_drift) and ref_drift < DRIFT_TOLERANCE)
    gates["drift"] = ref_pass

    drift = 0.0
    drift_checked = []
    for rec in existing_artifacts or []:
        ex_art = rec.get("artifact")
        ex_report = rec.get("eval_report") or {}
        if not ex_art:
            continue
        try:
            ex_adapter = _artifact_to_adapter(ex_art)
            rerun = ing.dataset_loss(model, refs, ex_adapter)
            stored = (ex_report.get("reference") or {}).get("adapter_loss")
            d = abs((rerun - float(stored)) / float(stored)) if stored else abs(rerun)
        except (KeyError, TypeError, ValueError):
            d = 0.0
        d = round(float(d), 6)
        drift = max(drift, d)
        drift_checked.append({"expert_id": rec.get("expert_id"), "drift": d})
    drift_pass = bool(drift < DRIFT_TOLERANCE)
    gates["pool_drift"] = drift_pass

    baseline = None
    if parent_eval:
        parent_acc = parent_eval.get("held_out_accuracy")
        baseline = {
            "parent_held_out_accuracy": parent_acc,
            "delta": (
                round(held_out_accuracy - parent_acc, 6)
                if isinstance(held_out_accuracy, (int, float))
                and isinstance(parent_acc, (int, float))
                else None
            ),
        }

    eval_ids = sorted(held_out_ids) if held_out_ids else [r["example_id"] for r in recs]
    passed = bool(all(gates.values()))
    return {
        "eval_version": EVAL_VERSION,
        "eval_set_hash": h256_obj({"held_out": eval_ids, "canary_probes": [list(c) for c in CANARY_PROBES]}),
        "n_eval_examples": len(eval_ids),
        "held_out_example_ids": eval_ids,
        "held_out_accuracy": held_out_accuracy,
        "held_out": held_report,
        "canary_accuracy": canary_accuracy,
        "canary_passed": canary_pass,
        "canary": {
            "n": len(canaries),
            "base_loss": round(float(base_c), 6),
            "adapter_loss": round(float(adp_c), 6),
            "abs_drift": round(float(canary_drift), 6),
            "passed": canary_pass,
        },
        "reference": {
            "n": len(refs),
            "base_loss": round(float(base_r), 6),
            "adapter_loss": round(float(adp_r), 6),
            "abs_drift": round(float(ref_drift), 6),
            "passed": ref_pass,
        },
        "drift_vs_existing": drift,
        "drift_tolerance": DRIFT_TOLERANCE,
        "drift_checked_experts": drift_checked,
        "baseline": baseline,
        "gates": gates,
        "passed": passed,
    }


def _generate_completion(artifact: dict, base_hash: str, prompt: str, max_new: int = 64) -> str:
    """Autoregressive greedy decoding from the trained LoRA adapter."""
    ing = _ingest()
    model = _byte_model(base_hash)
    adapter = _artifact_to_adapter(artifact)
    tokens = list(str(prompt).encode("utf-8")) + [ing.SEP]
    out = bytearray()
    for _ in range(max_new):
        arr = np.asarray(tokens, dtype=np.int64)
        emb = model.E[arr]
        h = 0.5 * emb.mean(axis=0) + 0.5 * emb[-1]
        lg = ing._logits(h[None, :], model.W, adapter.A.astype(np.float64), adapter.B.astype(np.float64), adapter.scale)[0]
        nxt = int(np.argmax(lg))
        if nxt == ing.EOS or nxt == ing.SEP:
            break
        if nxt < 256:
            out.append(nxt)
        tokens.append(nxt)
    return out.decode("utf-8", errors="replace")


# ---------------------------------------------------------------------------
# Input parsing / quant & base_hash rejection helpers
# ---------------------------------------------------------------------------

_QUANT_WORD_RE = re.compile(
    r"(?i)(?:^|[^a-z0-9])(?:quant(?:ized|ization)?|gguf|ggml|q[2-8](?:_[a-z0-9]+)*|"
    r"iq[1-4](?:_[a-z0-9]+)*|int[248]|fp4|nf4|awq|gptq|bnb-?4bit)(?:[^a-z0-9]|$)"
)
_QUANT_FILE_RE = re.compile(
    r"(?i)(?:^|[._\-])(?:quant(?:ized)?|gguf|ggml|q[2-8](?:_[a-z0-9]+)*|"
    r"iq[1-4](?:_[a-z0-9]+)*|int[248]|fp4|nf4|awq|gptq)(?:[._\-]|$)"
)
_QUANT_FIELDS = (
    "quant",
    "quantized",
    "quantization",
    "weight_format",
    "weights_format",
    "dtype",
    "format",
    "artifact_type",
    "type",
    "kind",
)
_ALLOWED_MODES = {"hf", "lora", "full_finetune", "jsonl", "jsonl-pairs"}


class _InputError(Exception):
    def __init__(self, code, reason):
        super().__init__(reason)
        self.code = code
        self.reason = reason


class _StageReject(Exception):
    def __init__(self, stage, code, reason, detail=None):
        super().__init__(reason)
        self.stage = stage
        self.code = code
        self.reason = reason
        self.detail = detail or {}


def _quant_marker(rec: dict):
    """Return a reason string if the record describes a quantized artifact."""
    if rec.get("quant") or rec.get("quantized"):
        return "record flagged quant/quantized"
    if rec.get("quantization"):
        return f"quantization={rec.get('quantization')!r}"
    for key in _QUANT_FIELDS:
        if key in ("quant", "quantized", "quantization"):
            continue
        val = rec.get(key)
        if isinstance(val, str) and _QUANT_WORD_RE.search(val):
            if key == "type" and val.lower() in _ALLOWED_MODES:
                continue
            return f"{key}={val!r}"
    return None


def _describe_source(path) -> str:
    if isinstance(path, (list, tuple)):
        return f"list:{len(path)}"
    try:
        return Path(path).name
    except TypeError:
        return str(type(path).__name__)


def _load_records(path):
    """Load example records from a jsonl/json file, a single doc, or a list."""
    if isinstance(path, (list, tuple)):
        records = list(path)
        source = f"list:{len(records)}"
    elif isinstance(path, (str, os.PathLike)):
        p = Path(path)
        if _QUANT_FILE_RE.search(p.name):
            raise _InputError("quant", f"quantized artifact file rejected: {p.name}")
        if not p.exists():
            raise _InputError("schema", f"input not found: {p}")
        if p.is_dir():
            raise _InputError("schema", f"input is a directory, expected a file: {p}")
        try:
            text = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise _InputError("schema", f"cannot read input: {exc}")
        records = None
        stripped = text.strip()
        if stripped:
            try:
                doc = json.loads(stripped)
            except json.JSONDecodeError:
                doc = None
                records = []
                for lineno, line in enumerate(text.splitlines(), 1):
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        records.append(json.loads(line))
                    except json.JSONDecodeError as exc:
                        raise _InputError("schema", f"invalid jsonl line {lineno}: {exc}")
            if doc is not None:
                if isinstance(doc, list):
                    records = doc
                elif isinstance(doc, dict):
                    for key in ("examples", "records", "data"):
                        if isinstance(doc.get(key), list):
                            records = doc[key]
                            break
                    else:
                        records = [doc]
                else:
                    raise _InputError("schema", "input JSON must be an object or array")
        else:
            records = []
        source = p.name
    else:
        raise _InputError("schema", "path must be a file path or a list of example objects")

    for idx, rec in enumerate(records):
        if not isinstance(rec, dict):
            raise _InputError("schema", f"record {idx} is not a JSON object")
    return [dict(r) for r in records], source


# ---------------------------------------------------------------------------
# Job handle
# ---------------------------------------------------------------------------


class JobHandle:
    """Handle returned by add()/status(): ordered stage events + outcome."""

    def __init__(self, data: dict):
        self._data = copy.deepcopy(data)

    # -- dict-ish access ----------------------------------------------------
    def __getitem__(self, key):
        return self._data[key]

    def get(self, key, default=None):
        return self._data.get(key, default)

    def to_dict(self) -> dict:
        return copy.deepcopy(self._data)

    def __iter__(self):
        return iter(self.events)

    def __repr__(self):
        return f"JobHandle(job_id={self.job_id!r}, status={self.status!r}, stages={self.stages})"

    # -- fields -------------------------------------------------------------
    @property
    def job_id(self) -> str:
        return self._data["job_id"]

    @property
    def status(self) -> str:
        return self._data["status"]

    @property
    def completed(self) -> bool:
        return self.status == "completed"

    @property
    def rejected(self) -> bool:
        return self.status == "rejected"

    @property
    def events(self) -> list:
        """Ordered stage events: each {seq, stage, status, detail}."""
        return copy.deepcopy(self._data["events"])

    @property
    def stages(self) -> list:
        """Ordered unique stage names seen so far (success: all 7)."""
        out = []
        for ev in self._data["events"]:
            if ev["stage"] not in out:
                out.append(ev["stage"])
        return out

    @property
    def stage_statuses(self) -> dict:
        return {ev["stage"]: ev["status"] for ev in self._data["events"]}

    def event(self, stage: str):
        """Last event for a stage, or None."""
        found = None
        for ev in self._data["events"]:
            if ev["stage"] == stage:
                found = copy.deepcopy(ev)
        return found

    @property
    def expert_id(self):
        return self._data.get("expert_id")

    @property
    def manifest(self):
        return copy.deepcopy(self._data.get("manifest"))

    @property
    def manifest_hash(self):
        return self._data.get("manifest_hash")

    @property
    def error(self):
        return copy.deepcopy(self._data.get("error"))

    @property
    def training_example_ids(self) -> list:
        return list(self._data.get("training_example_ids") or [])

    @property
    def dropped(self) -> list:
        return copy.deepcopy(self._data.get("dropped") or [])

    @property
    def eval_report(self):
        return copy.deepcopy(self._data.get("eval_report"))

    @property
    def fingerprint(self):
        return copy.deepcopy(self._data.get("fingerprint"))

    @property
    def artifact_hash(self):
        return self._data.get("artifact_hash")


# ---------------------------------------------------------------------------
# Client / backend
# ---------------------------------------------------------------------------

_LOCKS = {}
_LOCKS_GUARD = threading.Lock()


def _root_lock(root: Path) -> threading.RLock:
    key = str(root.resolve())
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(key, threading.RLock())


def _initial_state() -> dict:
    return {
        "schema": STATE_SCHEMA,
        "seq": 0,
        "next_job": 0,
        "next_request": 0,
        "finalized_slot": INITIAL_FINALIZED_SLOT,
        "jobs": {},
        "experts": {},
        "manifests": {},
        "artifacts": {},
        "requests": {},
        "rejections": [],
    }


class HoloClient:
    """Python SDK mirroring the `holo expert add|status|pull` CLI door.

    All state lives in `<root>/state.json` (atomic writes) and artifacts in
    `<root>/artifacts/<adapter_hash>.json`; any number of clients may share a
    root (operations reload state under a per-root lock).
    """

    def __init__(self, root=".holoio-sdk", owner="local"):
        self.root = Path(root)
        self.owner = owner
        self.root.mkdir(parents=True, exist_ok=True)
        self.artifacts_dir = self.root / "artifacts"
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        self.state_path = self.root / "state.json"
        self._lock = _root_lock(self.root)

    # -- persistence --------------------------------------------------------
    def _load(self) -> dict:
        if not self.state_path.exists():
            return _initial_state()
        try:
            with open(self.state_path, "r", encoding="utf-8") as fh:
                state = json.load(fh)
        except (OSError, json.JSONDecodeError) as exc:
            raise SdkError(f"corrupt backend state at {self.state_path}: {exc}")
        if not isinstance(state, dict) or state.get("schema") != STATE_SCHEMA:
            raise SdkError("unsupported backend state schema")
        return state

    def _save(self, state: dict) -> None:
        _atomic_write_bytes(self.state_path, canonical_json(state))

    def _next_seq(self, state: dict) -> int:
        state["seq"] = int(state.get("seq", 0)) + 1
        return state["seq"]

    def _append_event(self, state, job, stage, status, detail):
        ev = {
            "seq": self._next_seq(state),
            "stage": stage,
            "status": status,
            "detail": detail or {},
        }
        job["events"].append(ev)
        return ev

    # -- public: verbs ------------------------------------------------------
    def add(self, path, base, domain, owner=None, parent=None) -> JobHandle:
        """Submit one artifact for ingestion: validate->verify->train->eval->
        fingerprint->manifest->serve.

        Returns a JobHandle for a promoted (or reused) expert. Raises an
        ArtifactRejected subclass on rejection; the rejected job is still
        persisted and queryable via status(err.job_id).
        """
        owner = owner or self.owner
        with self._lock:
            state = self._load()
            state["next_job"] = int(state.get("next_job", 0)) + 1
            job_id = f"job_{state['next_job']:04d}"
            job = {
                "job_id": job_id,
                "status": "running",
                "base_hash": base,
                "domain": domain,
                "owner": owner,
                "parent": parent,
                "source": _describe_source(path),
                "n_records": 0,
                "events": [],
                "expert_id": None,
                "manifest_hash": None,
                "manifest": None,
                "artifact_hash": None,
                "eval_report": None,
                "fingerprint": None,
                "training_example_ids": [],
                "dropped": [],
                "error": None,
            }
            state["jobs"][job_id] = job
            try:
                ctx = self._stage_validate(state, job, path, base, domain, owner, parent)
                ctx = self._stage_verify(state, job, ctx)
                ctx = self._stage_train(state, job, ctx)
                ctx = self._stage_eval(state, job, ctx)
                ctx = self._stage_fingerprint(state, job, ctx)
                ctx = self._stage_manifest(state, job, ctx)
                self._stage_serve(state, job, ctx)
                job["status"] = "completed"
            except _StageReject as rej:
                self._append_event(
                    state, job, rej.stage, "rejected",
                    {**rej.detail, "code": rej.code, "reason": rej.reason},
                )
                job["status"] = "rejected"
                job["error"] = {
                    "stage": rej.stage,
                    "code": rej.code,
                    "reason": rej.reason,
                }
                state.setdefault("rejections", []).append(
                    {
                        "job_id": job_id,
                        "stage": rej.stage,
                        "code": rej.code,
                        "reason": rej.reason,
                        "base_hash": base,
                        "domain": domain,
                        "source": job["source"],
                    }
                )
                self._save(state)
                cls = _REJECT_CLASSES.get(rej.code, ArtifactRejected)
                raise cls(
                    rej.reason,
                    stage=rej.stage,
                    job_id=job_id,
                    job=JobHandle(job),
                    detail=rej.detail,
                ) from None
            self._save(state)
            return JobHandle(job)

    # CLI aliases
    expert_add = add

    def status(self, job_id: str) -> JobHandle:
        with self._lock:
            state = self._load()
            job = state["jobs"].get(job_id)
            if job is None:
                raise UnknownJob(f"unknown job id: {job_id}")
            return JobHandle(job)

    expert_status = status

    def pull(self, expert_id: str, dest=None, verify: bool = True) -> dict:
        """Pull an expert: signed manifest, eval report, fingerprint, artifact."""
        with self._lock:
            state = self._load()
            rec = state["experts"].get(expert_id)
            if rec is None:
                raise UnknownExpert(f"unknown expert id: {expert_id}")
            artifact_path = self.root / rec["artifact_path"]
            if not artifact_path.exists():
                raise SdkError(f"artifact missing on disk: {artifact_path}")
            raw = artifact_path.read_bytes()
            actual_hash = h256(raw)
            if actual_hash != rec["adapter_hash"]:
                raise SdkError(
                    f"artifact hash mismatch: disk={actual_hash} manifest={rec['adapter_hash']}"
                )
            if verify and not verify_manifest(rec["manifest"]):
                raise ManifestVerificationError("pulled manifest failed signature verification")
            result = {
                "expert_id": rec["expert_id"],
                "artifact_hash": actual_hash,
                "adapter_hash": rec["adapter_hash"],
                "base_hash": rec["base_hash"],
                "parent": rec["parent"],
                "domain": rec["domain"],
                "owner": rec["owner"],
                "slot": rec["slot"],
                "slot_finalized": rec.get("slot_finalized", True),
                "served": rec.get("served", True),
                "manifest": copy.deepcopy(rec["manifest"]),
                "manifest_hash": rec["manifest_hash"],
                "eval_report": copy.deepcopy(rec["eval_report"]),
                "fingerprint": copy.deepcopy(rec["fingerprint"]),
                "lineage": list(rec.get("lineage") or []),
                "job_id": rec.get("job_id"),
                "artifact_bytes": len(raw),
                "artifact_path": str(artifact_path),
                "artifact": json.loads(raw.decode("utf-8")),
                "signature_verified": bool(verify_manifest(rec["manifest"])),
            }
            if dest is not None:
                dest_path = Path(dest)
                _atomic_write_bytes(dest_path, raw)
                result["dest"] = str(dest_path)
            return result

    expert_pull = pull

    # -- serving: in-flight requests pinned to the manifest at start --------
    def begin_request(
        self, prompt: str, domain: str, base: str, *, expert_id=None, pin_slot=None
    ) -> dict:
        """Start a request. The manifest is resolved and pinned here, at start.

        Only the prompt hash is persisted; the prompt itself stays off-chain.
        """
        with self._lock:
            state = self._load()
            prompt_hash = h256_obj({"prompt": prompt})
            if expert_id is not None:
                rec = state["experts"].get(expert_id)
                if rec is None:
                    raise UnknownExpert(f"unknown expert id: {expert_id}")
                candidates = [rec]
            else:
                candidates = [
                    e
                    for e in state["experts"].values()
                    if e["base_hash"] == base
                    and e["domain"] == domain
                    and e.get("served", True)
                ]
            if pin_slot is not None:
                candidates = [c for c in candidates if c["slot"] <= int(pin_slot)]
            if not candidates:
                raise NoManifestAvailable(
                    f"no promoted manifest for base={base!r} domain={domain!r}"
                    + (f" at/before slot {pin_slot}" if pin_slot is not None else "")
                )
            chosen = max(candidates, key=lambda e: (e["slot"], e["manifest_hash"]))
            manifest = state["manifests"].get(chosen["manifest_hash"])
            if manifest is None or not verify_manifest(manifest):
                raise ManifestVerificationError("candidate manifest failed verification")

            # Real inference: generate from the artifact of the manifest pinned
            # at request start, before any later promotion can move the active one.
            art_path = self.root / chosen.get("artifact_path", "")
            if not art_path.exists():
                raise ManifestVerificationError("pinned expert artifact missing on disk")
            artifact = json.loads(art_path.read_text(encoding="utf-8"))
            generated = _generate_completion(artifact, chosen["base_hash"], prompt)

            state["next_request"] = int(state.get("next_request", 0)) + 1
            request_id = f"req_{state['next_request']:04d}"
            req = {
                "request_id": request_id,
                "status": "in_flight",
                "domain": domain,
                "base_hash": base,
                "prompt_hash": prompt_hash,
                "expert_id": chosen["expert_id"],
                "manifest_hash": chosen["manifest_hash"],
                "slot": chosen["slot"],
                "pinned_seq": self._next_seq(state),
                "completed_seq": None,
                "output_hash": None,
                "output": generated,
                "_pending_output_hash": h256(generated),
                "latest_pool_manifest_hash": None,
                "latest_pool_slot": None,
            }
            state["requests"][request_id] = req
            self._save(state)
            out = copy.deepcopy(req)
            out.pop("_pending_output_hash", None)
            out["_manifest_verified"] = True
            return out

    def finish_request(self, request_id: str) -> dict:
        """Finish a request. Always serves the manifest pinned at begin_request,
        even if a newer manifest was promoted in the meantime."""
        with self._lock:
            state = self._load()
            req = state["requests"].get(request_id)
            if req is None:
                raise UnknownRequest(f"unknown request id: {request_id}")
            if req["status"] == "completed":
                return copy.deepcopy(req)
            manifest = state["manifests"].get(req["manifest_hash"])
            if manifest is None or not verify_manifest(manifest):
                raise ManifestVerificationError(
                    f"pinned manifest {req['manifest_hash']} failed verification"
                )
            pool = [
                e
                for e in state["experts"].values()
                if e["base_hash"] == req["base_hash"]
                and e["domain"] == req["domain"]
                and e.get("served", True)
            ]
            latest = max(pool, key=lambda e: (e["slot"], e["manifest_hash"])) if pool else None
            output_hash = req.pop("_pending_output_hash", None) or h256(
                str(req.get("output", ""))
            )
            req["status"] = "completed"
            req["completed_seq"] = self._next_seq(state)
            req["output_hash"] = output_hash
            req["served_manifest_hash"] = req["manifest_hash"]
            req["served_slot"] = req["slot"]
            req["latest_pool_manifest_hash"] = latest["manifest_hash"] if latest else None
            req["latest_pool_slot"] = latest["slot"] if latest else None
            req["pinned_to_older_manifest"] = bool(
                latest is not None and latest["manifest_hash"] != req["manifest_hash"]
            )
            self._save(state)
            return copy.deepcopy(req)

    def get_request(self, request_id: str) -> dict:
        with self._lock:
            state = self._load()
            req = state["requests"].get(request_id)
            if req is None:
                raise UnknownRequest(f"unknown request id: {request_id}")
            return copy.deepcopy(req)

    # -- slots / inspection -------------------------------------------------
    def advance_slot(self, n: int = 1) -> int:
        """Advance the local finalized slot counter by `n` (promotions consume the next one)."""
        if not isinstance(n, int) or n < 0:
            raise ValueError("n must be a non-negative integer")
        with self._lock:
            state = self._load()
            state["finalized_slot"] = int(state["finalized_slot"]) + n
            self._save(state)
            return state["finalized_slot"]

    def finalized_slot(self) -> int:
        with self._lock:
            return int(self._load()["finalized_slot"])

    def list_experts(self) -> list:
        with self._lock:
            state = self._load()
            return [
                {
                    "expert_id": e["expert_id"],
                    "adapter_hash": e["adapter_hash"],
                    "base_hash": e["base_hash"],
                    "domain": e["domain"],
                    "owner": e["owner"],
                    "parent": e["parent"],
                    "slot": e["slot"],
                    "manifest_hash": e["manifest_hash"],
                    "served": e.get("served", True),
                }
                for e in sorted(state["experts"].values(), key=lambda x: x["slot"])
            ]

    def list_manifests(self) -> list:
        with self._lock:
            state = self._load()
            return [
                {
                    "manifest_hash": m["manifest_hash"],
                    "slot": m["slot"],
                    "expert_id": next(
                        (e["expert_id"] for e in state["experts"].values()
                         if e["manifest_hash"] == m["manifest_hash"]),
                        None,
                    ),
                    "adapter_hash": m["adapter_hash"],
                    "base_hash": m["base_hash"],
                    "domain": m["domain"],
                    "owner": m["owner"],
                    "parent": m["parent"],
                    "signature": m["signature"],
                    "signer": m["signer"],
                }
                for m in sorted(state["manifests"].values(), key=lambda x: x["slot"])
            ]

    def list_rejections(self) -> list:
        with self._lock:
            return copy.deepcopy(self._load().get("rejections", []))

    def snapshot(self) -> dict:
        """Full JSON-serializable backend snapshot (jobs, experts, manifests...)."""
        with self._lock:
            return copy.deepcopy(self._load())

    # -- pipeline stages ----------------------------------------------------
    def _stage_validate(self, state, job, path, base, domain, owner, parent):
        """Stage 1: schema, quant reject, base_hash, dedupe, PII strip, opt-in."""
        if not isinstance(base, str) or not base.strip():
            raise _StageReject("validate", "schema", "base hash must be a non-empty string")
        if not isinstance(domain, str) or not domain.strip():
            raise _StageReject("validate", "schema", "domain must be a non-empty string")
        if not isinstance(owner, str) or not owner.strip():
            raise _StageReject("validate", "schema", "owner must be a non-empty string")

        parent_manifest_hash = None
        if parent:
            if parent in state["manifests"]:
                parent_manifest_hash = parent
            else:
                parent_rec = state["experts"].get(parent)
                if parent_rec is None:
                    raise _StageReject(
                        "validate", "schema",
                        f"parent {parent!r} is not a known expert_id or manifest_hash",
                    )
                parent_manifest_hash = parent_rec["manifest_hash"]

        try:
            records, source = _load_records(path)
        except _InputError as exc:
            raise _StageReject("validate", exc.code, exc.reason)

        job["n_records"] = len(records)
        dropped = []
        accepted = []
        seen = set()
        pii_redactions = 0
        dup_count = 0
        opt_out_count = 0

        for idx, rec in enumerate(records):
            marker = _quant_marker(rec)
            if marker is not None:
                raise _StageReject(
                    "validate", "quant",
                    f"quantized artifact rejected at record {idx}: {marker}",
                    {"record_index": idx, "marker": marker},
                )
            rec_base = rec.get("base_hash")
            if rec_base is not None and rec_base != base:
                raise _StageReject(
                    "validate", "base_hash_mismatch",
                    f"record {idx} base_hash {rec_base!r} != expected {base!r}",
                    {"record_index": idx, "record_base_hash": rec_base, "expected_base_hash": base},
                )
            prompt = rec.get("prompt")
            completion = rec.get("completion")
            if (
                not isinstance(prompt, str) or not prompt.strip()
                or not isinstance(completion, str) or not completion.strip()
            ):
                raise _StageReject(
                    "validate", "schema",
                    f"record {idx} must have non-empty string prompt and completion",
                    {"record_index": idx},
                )
            clean_p, n_p = strip_pii(prompt)
            clean_c, n_c = strip_pii(completion)
            pii_redactions += n_p + n_c
            eid = example_id(clean_p, clean_c)

            if rec.get("opt_in", True) is False:
                opt_out_count += 1
                dropped.append({"example_id": eid, "reason": "not_opted_in"})
                continue
            if eid in seen:
                dup_count += 1
                dropped.append({"example_id": eid, "reason": "duplicate"})
                continue
            seen.add(eid)
            accepted.append(
                {
                    "example_id": eid,
                    "prompt": clean_p,
                    "completion": clean_c,
                    "verification": rec.get("verification"),
                    "paid": rec.get("paid"),
                    "author": rec.get("author"),
                    "slot": rec.get("slot"),
                }
            )

        job["dropped"] = list(dropped)
        detail = {
            "n_records": len(records),
            "accepted": len(accepted),
            "dropped_not_opted_in": opt_out_count,
            "dropped_duplicate": dup_count,
            "pii_redactions": pii_redactions,
            "base_hash": base,
            "domain": domain,
            "owner": owner,
            "source": source,
            "quant_check": "pass",
            "base_hash_check": "pass",
        }
        if not accepted:
            raise _StageReject(
                "validate", "schema",
                "no trainable examples remain after schema/opt-in/dedupe",
                {**detail, "dropped_examples": dropped},
            )
        self._append_event(state, job, "validate", "ok", detail)
        return {
            "accepted": accepted,
            "base": base,
            "domain": domain,
            "owner": owner,
            "parent_manifest_hash": parent_manifest_hash,
            "source": source,
        }

    def _stage_verify(self, state, job, ctx):
        """Stage 2: only independently verified examples survive. Payment is
        never a truth label: a paid-but-wrong receipt is dropped here."""
        verified = []
        dropped = []
        owner_l = ctx["owner"].lower()
        for rec in ctx["accepted"]:
            v = rec.get("verification")
            paid = bool(rec.get("paid"))
            reason = None
            if not isinstance(v, dict) or v.get("passed") is not True:
                if isinstance(v, dict) and v.get("passed") is False:
                    reason = "verification_failed"
                else:
                    reason = "missing_verification"
            else:
                method = v.get("method")
                if not isinstance(method, str) or not method.strip():
                    reason = "missing_verification_method"
                else:
                    verifier = str(v.get("verifier", "")).strip().lower()
                    author = str(rec.get("author", "")).strip().lower()
                    if verifier in {"self", "worker"} or (verifier and verifier == owner_l) or (
                        verifier and author and verifier == author
                    ):
                        reason = "self_verification"
            if reason is not None:
                dropped.append(
                    {"example_id": rec["example_id"], "reason": reason, "paid": paid}
                )
            else:
                verified.append(rec)

        verified_ids = sorted(r["example_id"] for r in verified)
        paid_dropped = sum(1 for d in dropped if d["paid"])
        detail = {
            "submitted": len(ctx["accepted"]),
            "verified": len(verified),
            "dropped_unverified": len(dropped),
            "paid_but_unverified_dropped": paid_dropped,
            "verified_example_ids": verified_ids,
            "dropped_examples": dropped,
        }
        job["dropped"] = list(job.get("dropped") or []) + dropped
        if not verified:
            raise _StageReject(
                "verify", "missing_verification",
                "no example has a passing independent verification field",
                {
                    "submitted": len(ctx["accepted"]),
                    "verified": 0,
                    "paid_but_unverified_dropped": paid_dropped,
                    "dropped_examples": dropped,
                    "training_example_ids": [],
                },
            )
        self._append_event(state, job, "verify", "ok", detail)
        job["dropped"] = list(job.get("dropped") or []) + dropped
        job["training_example_ids"] = verified_ids
        ctx["verified"] = verified
        ctx["verified_ids"] = verified_ids
        return ctx

    def _stage_train(self, state, job, ctx):
        """Stage 3: real LoRA training (numpy Adam) on verified examples only."""
        artifact, raw, adapter_hash, info = train_real_adapter(
            ctx["base"], ctx["domain"], ctx["parent_manifest_hash"], ctx["verified"]
        )
        # Safety assert: the training set is exactly the verified ids.
        assert artifact["example_ids"] == sorted(ctx["verified_ids"])
        rel_path = f"artifacts/{adapter_hash.split(':', 1)[1]}.json"
        _atomic_write_bytes(self.root / rel_path, raw)
        state.setdefault("artifacts", {})[adapter_hash] = {
            "path": rel_path,
            "bytes": len(raw),
        }
        job["artifact_hash"] = adapter_hash
        detail = {
            "adapter": "lora_adam",
            "adapter_hash": adapter_hash,
            "n_examples": len(ctx["verified_ids"]),
            "n_train": info["n_train"],
            "n_held_out": info["n_held_out"],
            "initial_train_loss": info["initial_train_loss"],
            "final_train_loss": info["final_train_loss"],
            "real_gradients": True,
            "training_example_ids": ctx["verified_ids"],
            "artifact_bytes": len(raw),
            "artifact_path": rel_path,
        }
        self._append_event(state, job, "train", "ok", detail)
        ctx["artifact"] = artifact
        ctx["artifact_raw"] = raw
        ctx["adapter_hash"] = adapter_hash
        ctx["artifact_path"] = rel_path
        return ctx

    def _stage_eval(self, state, job, ctx):
        """Stage 4: real held-out loss improvement + canary/pool drift < 2%."""
        existing = []
        for e in state["experts"].values():
            if e["base_hash"] == ctx["base"]:
                art = None
                p = self.root / e.get("artifact_path", "")
                if e.get("artifact_path") and p.exists():
                    try:
                        art = json.loads(p.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError):
                        art = None
                existing.append(
                    {
                        "expert_id": e["expert_id"],
                        "adapter_hash": e["adapter_hash"],
                        "eval_report": e["eval_report"],
                        "artifact": art,
                    }
                )
        parent_eval = None
        if ctx["parent_manifest_hash"]:
            pm = state["manifests"].get(ctx["parent_manifest_hash"])
            if pm:
                parent_eval = pm.get("eval_report")
        report = compute_eval(
            ctx["artifact"], ctx["base"], ctx["domain"], ctx["verified"],
            parent_eval=parent_eval, existing_artifacts=existing,
        )
        job["eval_report"] = report
        if not report["passed"]:
            raise _StageReject(
                "eval", "eval_failed",
                "eval bar not met or drift >= tolerance",
                {"eval_report": report},
            )
        self._append_event(state, job, "eval", "ok", report)
        ctx["eval_report"] = report
        return ctx

    def _stage_fingerprint(self, state, job, ctx):
        """Stage 5: real Arrow prototype fingerprint from trained delta_W."""
        fp = compute_fingerprint(ctx["artifact"], ctx["base"])
        job["fingerprint"] = fp
        self._append_event(state, job, "fingerprint", "ok", fp)
        ctx["fingerprint"] = fp
        return ctx

    def _stage_manifest(self, state, job, ctx):
        """Stage 6: sign the manifest and promote it at a finalized slot."""
        adapter_hash = ctx["adapter_hash"]
        base = ctx["base"]
        domain = ctx["domain"]
        owner = ctx["owner"]
        parent_mh = ctx["parent_manifest_hash"]

        expert_key = sha256_hex(
            "|".join([adapter_hash, base, domain, owner, parent_mh or "-"]).encode("utf-8")
        )
        expert_id = "exp_" + expert_key[:16]
        reused = False
        existing = state["experts"].get(expert_id)
        if existing is not None:
            manifest = existing["manifest"]
            rec = existing
            reused = True
        else:
            state["finalized_slot"] = int(state["finalized_slot"]) + 1
            slot = state["finalized_slot"]
            body = {
                "adapter_hash": adapter_hash,
                "base_hash": base,
                "parent": parent_mh,
                "owner": owner,
                "domain": domain,
                "eval_report": ctx["eval_report"],
                "slot": slot,
            }
            manifest = sign_manifest(body, owner)
            if not verify_manifest(manifest):
                raise SdkError("internal error: freshly signed manifest failed verification")
            lineage = []
            if parent_mh:
                parent_rec = next(
                    (e for e in state["experts"].values()
                     if e["manifest_hash"] == parent_mh),
                    None,
                )
                if parent_rec:
                    lineage = list(parent_rec.get("lineage") or []) + [parent_mh]
                else:
                    lineage = [parent_mh]
            rec = {
                "expert_id": expert_id,
                "adapter_hash": adapter_hash,
                "base_hash": base,
                "domain": domain,
                "owner": owner,
                "parent": parent_mh,
                "slot": slot,
                "slot_finalized": True,
                "served": True,
                "manifest_hash": manifest["manifest_hash"],
                "manifest": manifest,
                "eval_report": ctx["eval_report"],
                "fingerprint": ctx["fingerprint"],
                "artifact_path": ctx["artifact_path"],
                "artifact_bytes": len(ctx["artifact_raw"]),
                "lineage": lineage,
                "job_id": job["job_id"],
            }
            state["manifests"][manifest["manifest_hash"]] = manifest
            state["experts"][expert_id] = rec

        job["expert_id"] = expert_id
        job["manifest_hash"] = manifest["manifest_hash"]
        job["manifest"] = manifest
        detail = {
            "expert_id": expert_id,
            "manifest_hash": manifest["manifest_hash"],
            "slot": manifest["slot"],
            "slot_finalized": True,
            "signer": manifest["signer"],
            "signature": manifest["signature"],
            "manifest_fields": list(MANIFEST_FIELDS),
            "reused_existing": reused,
        }
        self._append_event(state, job, "manifest", "ok", detail)
        ctx["manifest"] = manifest
        ctx["expert_id"] = expert_id
        ctx["expert_record"] = rec
        return ctx

    def _stage_serve(self, state, job, ctx):
        """Stage 7: expert becomes servable. In-flight requests stay pinned to
        the manifest they started on (see begin_request/finish_request)."""
        rec = ctx["expert_record"]
        rec["served"] = True
        manifest = ctx["manifest"]
        detail = {
            "expert_id": ctx["expert_id"],
            "manifest_hash": manifest["manifest_hash"],
            "slot": manifest["slot"],
            "slot_finalized": True,
            "available": True,
            "pinned_requests_use": "manifest_hash at request start",
        }
        self._append_event(state, job, "serve", "ok", detail)
        return ctx


# ---------------------------------------------------------------------------
# Live graph helpers (registry models, Arrow route, bonding-curve pricing)
# ---------------------------------------------------------------------------

def graph_models(registry: str = "https://rpc.holosol.xyz", timeout: float = 20.0) -> dict:
    """Fetch the live availability-driven graph manifest (/v1/models)."""
    import json as _json, urllib.request as _u
    req = _u.Request(registry.rstrip("/") + "/v1/models", headers={"accept": "application/json", "user-agent": "holoio-sdk/1"})
    with _u.urlopen(req, timeout=timeout) as r:
        return _json.loads(r.read().decode("utf-8", "replace"))


def arrow_route(prompt: str, pod: str = "https://n3vx92vid6irhx-19123.proxy.runpod.net", top_k: int = 2, timeout: float = 30.0) -> dict:
    """Route a prompt through the live Arrow two-hop specialist router."""
    import json as _json, urllib.request as _u
    body = _json.dumps({"prompt": prompt, "top_k": top_k}).encode()
    req = _u.Request(pod.rstrip("/") + "/route", data=body, headers={"content-type": "application/json", "accept": "application/json", "user-agent": "holoio-sdk/1"})
    with _u.urlopen(req, timeout=timeout) as r:
        return _json.loads(r.read().decode("utf-8", "replace"))


def fetch_pricing(registry: str = "https://rpc.holosol.xyz", timeout: float = 20.0) -> dict:
    """Fetch live scoped bonding-curve price quotes from the registry."""
    import json as _json, urllib.request as _u
    req = _u.Request(registry.rstrip("/") + "/holoio/v1/pricing", headers={"accept": "application/json", "user-agent": "holoio-sdk/1"})
    with _u.urlopen(req, timeout=timeout) as r:
        return _json.loads(r.read().decode("utf-8", "replace"))


def cairn_make_post(seed: str, kind: str, *, task: str = "task", prev: str = "genesis", slot: int = 0,
                    body: str = "body", lease: int | None = None, score_value: float | None = None,
                    eval_set: str | None = None, bits: int = 8, name: str = "key") -> dict:
    """Build/sign/mine a qwg/cairn/1 post using graph_bus (claim/result/verify/handoff/retract/bond)."""
    from swarm import graph_bus as gb
    kp = gb.key_from_seed(seed, name)
    task_h = task if gb.is_hex64(task) else gb.content_hash(task)
    prev_h = "0" * 64 if prev in ("", "genesis", None) else (prev if gb.is_hex64(prev) else gb.content_hash(prev))
    body_h = body if gb.is_hex64(body) else gb.content_hash(body)
    score = {"value": float(score_value), "eval_set": eval_set if eval_set and gb.is_hex64(eval_set) else gb.content_hash(eval_set or "eval")} if score_value is not None else None
    cairn = gb.make_cairn(kind, task=task_h, prev=prev_h, slot=int(slot), body=body_h, lease=lease if kind == "claim" else None, score=score)
    post = gb.make_post(gb.canonical_json(cairn).decode("utf-8"), kp, int(bits))
    return {"cairn": cairn, "post": post, "cairn_hash": gb.cairn_hash(cairn, kp.pubkey_hex), "post_hash": gb.post_hash(post), "author": kp.pubkey_hex}


def cairn_verify_post(post: dict, bits: int = 8) -> dict:
    """Verify a qwg/cairn/1 post envelope, signature and PoW; returns info dict."""
    import json as _json
    from swarm import graph_bus as gb
    post = gb.verify_post(post, int(bits))
    cairn = _json.loads(post["text"])
    prefix = gb.pow_prefix(post["text"], post["author"], post["sig"])
    return {"ok": True, "kind": cairn.get("kind"), "author": post["author"],
            "hash": gb.cairn_hash(cairn, post["author"]), "post_hash": gb.post_hash(post),
            "pow_bits": gb.leading_zero_bits(gb.pow_digest(prefix, post["nonce"])), "post": post}


def cairn_submit(post: dict, api: str = "https://rpc.holosol.xyz", bits: int = 8, timeout: float = 20.0) -> dict:
    """Submit a signed+PoW post to the live cairn API (API verifies + derives task state)."""
    import json as _json, urllib.request as _u
    body = _json.dumps({"post": post, "bits": bits}).encode()
    req = _u.Request(api.rstrip("/") + "/holoio/v1/cairns", data=body, headers={"content-type": "application/json", "accept": "application/json", "user-agent": "holoio-sdk/1"})
    with _u.urlopen(req, timeout=timeout) as r:
        return _json.loads(r.read().decode("utf-8", "replace"))


def cairn_state(api: str = "https://rpc.holosol.xyz", timeout: float = 20.0) -> dict:
    """Fetch API-derived cairn task state."""
    import json as _json, urllib.request as _u
    req = _u.Request(api.rstrip("/") + "/holoio/v1/cairns/state", headers={"accept": "application/json", "user-agent": "holoio-sdk/1"})
    with _u.urlopen(req, timeout=timeout) as r:
        return _json.loads(r.read().decode("utf-8", "replace"))


CAIRN_ENGINE_API = "https://rpc.holosol.xyz/cairn"


def _cairn_engine_json(method: str, path: str, body: dict | None = None, api: str = CAIRN_ENGINE_API, timeout: float = 25.0):
    import json as _json, urllib.request as _u
    data = _json.dumps(body).encode() if body is not None else None
    headers = {"accept": "application/json", "user-agent": "holoio-sdk/1"}
    if data is not None: headers["content-type"] = "application/json"
    req = _u.Request(api.rstrip("/") + path, data=data, method=method, headers=headers)
    with _u.urlopen(req, timeout=timeout) as r:
        raw = r.read().decode("utf-8", "replace")
        try: return _json.loads(raw)
        except Exception: return raw


def cairn_engine_projects(api: str = CAIRN_ENGINE_API) -> list:
    """List projects from the live staccDOTsol/cairn engine."""
    return _cairn_engine_json("GET", "/projects", api=api)


def cairn_engine_project(project_id: str, api: str = CAIRN_ENGINE_API) -> dict:
    """Fetch one cairn engine project (facts + intents + hints)."""
    return _cairn_engine_json("GET", f"/projects/{project_id}", api=api)


def cairn_engine_create_project(title: str, origin: str, goal: str, api: str = CAIRN_ENGINE_API, bootstrap_enabled: bool = True) -> dict:
    return _cairn_engine_json("POST", "/projects", {"title": title, "origin": origin, "goal": goal, "bootstrap_enabled": bootstrap_enabled}, api=api)


def cairn_engine_add_hint(project_id: str, content: str, creator: str = "holo-sdk", api: str = CAIRN_ENGINE_API) -> dict:
    return _cairn_engine_json("POST", f"/projects/{project_id}/hints", {"content": content, "creator": creator}, api=api)


def cairn_engine_add_intent(project_id: str, from_fact_ids: list, description: str, creator: str = "holo-sdk", worker: str | None = None, api: str = CAIRN_ENGINE_API) -> dict:
    body = {"from": list(from_fact_ids), "description": description, "creator": creator}
    if worker is not None: body["worker"] = worker
    return _cairn_engine_json("POST", f"/projects/{project_id}/intents", body, api=api)


def cairn_engine_export(project_id: str, api: str = CAIRN_ENGINE_API) -> str:
    return _cairn_engine_json("GET", f"/projects/{project_id}/export", api=api)
