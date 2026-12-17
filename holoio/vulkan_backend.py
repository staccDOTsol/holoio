"""Vulkan/GGUF llama-server serving backend + X-Holo-Receipt emission.

This module is the router-facing serving backend for the HOLOIO-1 GGUF artefact
running on llama.cpp's Vulkan backend (AMD Radeon 8060S / Vulkan0 in our runs).
It exposes:

  * ``HoloVulkanBackend``  - Python client/helper that sends raw token-ID
    prompts (or v1 HOLOIO task payloads) to llama-server ``/completion`` and
    builds an ``hr1`` receipt (payment / verification / slot + f version and
    manifest(S) reference) for every served response.
  * ``make_server``       - a small HTTP proxy/router backend that sits in front
    of llama-server and emits ``X-Holo-Receipt`` + manifest headers on every
    response.  llama-server itself cannot emit custom headers.
  * CLI (``python -m holoio.vulkan_backend``): ``manifest``, ``complete``,
    ``serve``, ``decode``.

Receipt header format (same canonical ``hr1`` schema as holo-gw / aichat):

    hr1.<key_id>.<base64url(canonical-json(receipt))>.<base64url(signature)>

``sig_alg`` is ``ed25519`` when the ``cryptography`` package is available and
``hmac-sha256`` (stdlib fallback) otherwise.  The receipt always carries the
three separate SPEC fields:

    payment       - null or a payment descriptor (never trust / truth)
    verification  - {"status": ..., "ref": ...} independent check (default unverified)
    slot          - finalized Solana slot fixing the manifest(S) used
  + f             - manifest rule version (holo-f/1)
  + manifest      - {"slot", "sha256", "f", "expert"} of manifest(S)
  + body          - sha256 of the exact HTTP response body bytes
  + model_sha / gguf_sha256 / input_sha / output_sha / backend / timings.

Prompts are raw token IDs ``[BOS, task, payload bytes..., SEP]`` because the
GGUF uses the placeholder llama/SPM tokenizer (raw IDs bypass tokenization).
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:  # optional on the AMD fullstacc venv
    from cryptography.hazmat.primitives.asymmetric.ed25519 import (
        Ed25519PrivateKey,
        Ed25519PublicKey,
    )
    from cryptography.hazmat.primitives.serialization import (
        Encoding,
        PublicFormat,
    )
    HAS_CRYPTO = True
except Exception:  # pragma: no cover - Windows AMD venv lacks cryptography
    HAS_CRYPTO = False

from .vocab import BOS, EOS, SEP, TASKS, TASKS_V2, TASK_NAMES

F_VERSION = "holo-f/1"
RECEIPT_VERSION = "holo/receipt/1"
RUN_VERSION = "holo/gguf-run/1"
HEADER_NAME = "X-Holo-Receipt"
MANIFEST_SLOT_HEADER = "X-Holo-Manifest-Slot"
MANIFEST_SHA_HEADER = "X-Holo-Manifest-Sha256"
MANIFEST_F_HEADER = "X-Holo-Manifest-F"
MAX_HEADER_BYTES = 8192
DEFAULT_MANIFEST_SLOT = 0  # callers serving live traffic must pass a real slot

# n_predict used by holoio.runtime.HoloIO.lm_generate for each v1 task
_MAX_NEW_OFFSET = {
    "echo": lambda n: n + 4,
    "frame": lambda n: n + 4,
    "bt_hs": lambda n: 72,
    "bt_msg": lambda n: n + 8,
    "tracker": lambda n: 40,
    "ctx": lambda n: 8,
    "ack": lambda n: n + 8,
}


class ReceiptError(ValueError):
    """Invalid receipt header / payload."""


# ---------------------------------------------------------------------------
# Canonical encoding helpers
# ---------------------------------------------------------------------------
def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_json_bytes(obj) -> bytes:
    return json.dumps(
        obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64u_decode(text: str) -> bytes:
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except Exception as exc:  # noqa: BLE001
        raise ReceiptError(f"base64url decode failed: {exc}") from exc


# ---------------------------------------------------------------------------
# Manifest(S) helper
# ---------------------------------------------------------------------------
def make_manifest(
    slot: int,
    model_sha: str,
    gguf_sha256: str | None = None,
    expert: str = "holoio-1",
    domain: str = "compiled-byte-codec",
    backend: str = "amd_vulkan_llama_cpp",
    listed: bool = True,
    canonical: bool = False,
) -> dict:
    """Build a slot-pinned manifest(S) document for the Vulkan GGUF expert.

    ``canonical`` defaults to False: this backend does not claim f has assigned
    verifiers / canonical status (same honesty rule as /v1/models gate 5).
    """
    if not isinstance(slot, int) or isinstance(slot, bool) or slot < 0:
        raise ValueError("manifest slot must be a non-negative integer")
    entry = {
        "id": expert,
        "model_sha": model_sha,
        "gguf_sha256": gguf_sha256,
        "backend": backend,
        "domain": domain,
        "listed": bool(listed),
        "canonical": bool(canonical),
        "manifest_slot": int(slot),
    }
    return {
        "slot": int(slot),
        "f": F_VERSION,
        "rule": "slot-pinned signed hash list; canonical=false until f assigns verifiers",
        "experts": [entry],
    }


def manifest_sha256(manifest: dict) -> str:
    return sha256_hex(canonical_json_bytes(manifest))


def load_manifest(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        manifest = json.load(fh)
    if not isinstance(manifest, dict) or "slot" not in manifest:
        raise ValueError("manifest JSON must be an object with slot/f/experts")
    if manifest.get("f") != F_VERSION:
        raise ValueError(f"manifest f must be {F_VERSION!r}, got {manifest.get('f')!r}")
    return manifest


# ---------------------------------------------------------------------------
# Receipt signing / verification
# ---------------------------------------------------------------------------
class ReceiptSigner:
    """Signs hr1 receipt headers. Ed25519 if cryptography is importable, else HMAC-SHA256."""

    def __init__(self, key_material: bytes | str, key_id: str = "w7-vulkan", alg: str | None = None):
        if isinstance(key_material, str):
            key_material = key_material.encode("utf-8")
        self.key_material = bytes(key_material)
        self.key_id = key_id
        if alg is None:
            alg = "ed25519" if HAS_CRYPTO else "hmac-sha256"
        if alg == "ed25519":
            if not HAS_CRYPTO:
                raise ReceiptError("ed25519 requested but cryptography is not installed")
            seed = (
                self.key_material
                if len(self.key_material) == 32
                else hashlib.sha256(self.key_material).digest()
            )
            self._priv = Ed25519PrivateKey.from_private_bytes(seed)
            self._hmac_key = None
            self.alg = "ed25519"
            self.public_key_hex = self._priv.public_key().public_bytes(
                Encoding.Raw, PublicFormat.Raw
            ).hex()
        elif alg == "hmac-sha256":
            self._priv = None
            self._hmac_key = self.key_material
            self.alg = "hmac-sha256"
            self.public_key_hex = None
        else:
            raise ReceiptError(f"unsupported signing alg {alg!r}")

    @classmethod
    def from_seed(cls, seed: str | bytes, key_id: str = "w7-vulkan", alg: str | None = None):
        return cls(seed, key_id=key_id, alg=alg)

    @classmethod
    def from_key_file(cls, path: str, alg: str | None = None):
        raw = json.loads(Path(path).read_text())
        return cls(
            raw.get("private_key_hex") or raw.get("seed") or raw.get("key"),
            key_id=raw.get("key_id", "w7-vulkan"),
            alg=alg or raw.get("sig_alg"),
        )

    def sign(self, signing_input: bytes) -> bytes:
        if self.alg == "ed25519":
            return self._priv.sign(signing_input)
        return hmac.new(self._hmac_key, signing_input, hashlib.sha256).digest()

    def encode_header(self, receipt: dict) -> str:
        payload_b64 = b64u_encode(canonical_json_bytes(receipt))
        signing_input = f"hr1.{self.key_id}.{payload_b64}".encode("ascii")
        sig_b64 = b64u_encode(self.sign(signing_input))
        header = f"hr1.{self.key_id}.{payload_b64}.{sig_b64}"
        if len(header) > MAX_HEADER_BYTES:
            raise ReceiptError(f"X-Holo-Receipt header exceeds {MAX_HEADER_BYTES} bytes")
        return header


def _validate_receipt_fields(obj: dict) -> None:
    """Same required fields / types as scripts/rebuild_gates.decode_hr1_receipt."""
    if not isinstance(obj, dict):
        raise ReceiptError("payload is not an object")
    required = {"v", "kind", "id", "slot", "f", "body", "payment", "verification"}
    missing = sorted(required - set(obj))
    if missing:
        raise ReceiptError(f"missing receipt fields: {missing}")
    if obj.get("v") != RECEIPT_VERSION:
        raise ReceiptError(f"bad receipt version {obj.get('v')!r}")
    if obj.get("kind") not in ("inference", "rpc"):
        raise ReceiptError("bad kind")
    if not isinstance(obj.get("slot"), int) or isinstance(obj.get("slot"), bool) or obj["slot"] < 0:
        raise ReceiptError("slot must be a non-negative finalized integer")
    if not isinstance(obj.get("f"), str) or not re.match(r"^holo-f/[0-9]+$", obj["f"]):
        raise ReceiptError("bad f version")
    if not isinstance(obj.get("body"), str) or not re.match(r"^[0-9a-f]{64}$", obj["body"]):
        raise ReceiptError("body must be sha256 hex")
    if obj.get("payment") is not None and not isinstance(obj.get("payment"), dict):
        raise ReceiptError("payment must be null or object")
    ver = obj.get("verification")
    if (
        not isinstance(ver, dict)
        or set(ver) != {"status", "ref"}
        or ver.get("status") not in ("unverified", "pending", "verified", "failed")
    ):
        raise ReceiptError("verification must be {status,ref}")
    if ver["status"] == "unverified":
        if ver["ref"] is not None:
            raise ReceiptError("unverified verification ref must be null")
    elif not isinstance(ver["ref"], str) or not ver["ref"]:
        raise ReceiptError("verification ref required when status != unverified")
    if "manifest" in obj and obj["manifest"] is not None and not isinstance(obj["manifest"], (str, dict)):
        raise ReceiptError("manifest must be string or object")


def decode_receipt(header: str) -> dict:
    """Decode and validate a canonical hr1 X-Holo-Receipt header (no signature check)."""
    if not isinstance(header, str) or not header.startswith("hr1."):
        raise ReceiptError("not hr1.<key_id>.<payload_b64>.<sig_b64>")
    parts = header.split(".")
    if len(parts) != 4:
        raise ReceiptError("hr1 must have exactly 4 dot-separated parts")
    _prefix, key_id, payload_b64, sig_b64 = parts
    if not re.match(r"^[A-Za-z0-9_-]{1,32}$", key_id) or not sig_b64:
        raise ReceiptError("bad key_id or signature")
    raw = b64u_decode(payload_b64)
    try:
        obj = json.loads(raw.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise ReceiptError(f"payload decode failed: {type(exc).__name__}") from exc
    if canonical_json_bytes(obj) != raw:
        raise ReceiptError("payload is not canonical JSON")
    _validate_receipt_fields(obj)
    return obj


def verify_receipt(header: str, public_key_hex: str | None = None, hmac_key: bytes | str | None = None):
    """Verify signature and fields. Returns (receipt, error); error is None on success."""
    try:
        receipt = decode_receipt(header)
        parts = header.split(".")
        key_id, payload_b64, sig_b64 = parts[1], parts[2], parts[3]
        signing_input = f"hr1.{key_id}.{payload_b64}".encode("ascii")
        sig = b64u_decode(sig_b64)
        alg = receipt.get("sig_alg", "hmac-sha256")
        if alg == "ed25519":
            if not public_key_hex:
                raise ReceiptError("ed25519 receipt requires public_key_hex")
            if not HAS_CRYPTO:
                raise ReceiptError("cryptography not installed to verify ed25519")
            pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key_hex))
            pub.verify(sig, signing_input)
        else:
            if hmac_key is None:
                raise ReceiptError("hmac-sha256 receipt requires hmac_key")
            key = hmac_key.encode("utf-8") if isinstance(hmac_key, str) else hmac_key
            exp = hmac.new(key, signing_input, hashlib.sha256).digest()
            if not hmac.compare_digest(sig, exp):
                raise ReceiptError("HMAC mismatch")
        return receipt, None
    except Exception as exc:  # noqa: BLE001
        return None, f"{type(exc).__name__}: {exc}"


def make_receipt(
    *,
    kind: str,
    slot: int,
    f: str,
    body_sha256: str,
    input_sha256: str,
    output_sha256: str,
    model_sha: str,
    manifest: dict,
    signer: ReceiptSigner,
    payment: dict | None = None,
    verification: dict | None = None,
    backend: str = "amd_vulkan_llama_cpp",
    expert: str = "holoio-1",
    gguf_sha256: str | None = None,
    extra: dict | None = None,
) -> dict:
    """Build a receipt dict with separate payment / verification / slot fields."""
    if verification is None:
        verification = {"status": "unverified", "ref": None}
    if set(verification) != {"status", "ref"}:
        raise ReceiptError("verification must be exactly {'status','ref'}")
    m_slot = int(manifest.get("slot", slot))
    m_sha = manifest_sha256(manifest)
    ident_src = {
        "slot": slot,
        "f": f,
        "body": body_sha256,
        "input": input_sha256,
        "output": output_sha256,
        "model_sha": model_sha,
        "manifest_sha256": m_sha,
        "expert": expert,
    }
    receipt = {
        "v": RECEIPT_VERSION,
        "kind": kind,
        "id": sha256_hex(canonical_json_bytes(ident_src)),
        "slot": int(slot),
        "f": f,
        "ts": int(time.time() * 1000),
        "sig_alg": signer.alg,
        "model_sha": model_sha,
        "input_sha": input_sha256,
        "output_sha": output_sha256,
        "body": body_sha256,
        "payment": payment,
        "verification": verification,
        "manifest": {
            "slot": m_slot,
            "sha256": m_sha,
            "f": manifest.get("f", f),
            "expert": expert,
        },
        "backend": {"name": backend, "engine": "llama.cpp-vulkan", "expert": expert},
    }
    if gguf_sha256:
        receipt["gguf_sha256"] = gguf_sha256
    if extra:
        receipt.update(extra)
    _validate_receipt_fields(receipt)
    return receipt


def make_cairn(
    kind: str,
    *,
    task: str,
    prev: str,
    slot: int,
    body: str,
    score: dict | None = None,
    lease: int | None = None,
) -> dict:
    """Build a qwg/cairn/1 JSON object (SPEC §12) for this worker's trail.

    claim:    requires lease; no score.
    result / verify: require score {"value": number, "eval_set": 64-hex}.
    handoff / retract: no lease or score.
    Only a verify cairn from a different staked key feeds trust/training; this
    helper only builds the marker, posting/signing is the graph bus's job.
    """
    if kind not in ("claim", "result", "verify", "handoff", "retract"):
        raise ValueError(f"bad cairn kind {kind!r}")
    for name, val in (("task", task), ("prev", prev), ("body", body)):
        if not isinstance(val, str) or not re.match(r"^[0-9a-f]{64}$", val):
            raise ValueError(f"{name} must be 64-char sha256 hex")
    if not isinstance(slot, int) or isinstance(slot, bool) or slot < 0:
        raise ValueError("slot must be a non-negative integer")
    cairn = {
        "schema": "qwg/cairn/1",
        "kind": kind,
        "task": task,
        "prev": prev,
        "slot": int(slot),
        "body": body,
    }
    if kind == "claim":
        if not isinstance(lease, int) or isinstance(lease, bool) or lease <= 0:
            raise ValueError("claim needs positive integer lease")
        cairn["lease"] = int(lease)
    elif kind in ("result", "verify"):
        if (
            not isinstance(score, dict)
            or set(score) != {"value", "eval_set"}
            or not isinstance(score.get("value"), (int, float))
            or isinstance(score.get("value"), bool)
            or not isinstance(score.get("eval_set"), str)
            or not re.match(r"^[0-9a-f]{64}$", score["eval_set"])
        ):
            raise ValueError("result/verify need score {'value': number, 'eval_set': sha256}")
        cairn["score"] = {"value": float(score["value"]), "eval_set": score["eval_set"]}
    elif lease is not None or score is not None:
        raise ValueError(f"{kind} cairn takes neither lease nor score")
    return cairn


def cairn_hash(cairn: dict) -> str:
    return sha256_hex(canonical_json_bytes(cairn))


def attach_verification(
    receipt: dict,
    *,
    passed: bool,
    ref: str,
) -> dict:
    """Return a copy of receipt with an independent verification result attached.

    Never touches payment or slot; verification is the only field that can feed
    trust/training (SPEC 0).
    """
    if not ref:
        raise ReceiptError("verification ref required")
    out = json.loads(json.dumps(receipt))
    out["verification"] = {"status": "verified" if passed else "failed", "ref": str(ref)}
    _validate_receipt_fields(out)
    return out


# ---------------------------------------------------------------------------
# Prompt / n_predict helpers (HOLOIO-1 v1 byte tasks)
# ---------------------------------------------------------------------------
def task_token(task) -> int:
    if isinstance(task, int):
        if task not in TASK_NAMES:
            raise ValueError(f"unknown task token {task}")
        return task
    if task not in TASKS:
        raise ValueError(f"unknown v1 task {task!r}; supported: {sorted(TASKS)}")
    return TASKS[task]


def task_name(task) -> str:
    return TASK_NAMES[task_token(task)]


def max_new_for_task(task, src_len: int) -> int:
    name = task_name(task)
    fn = _MAX_NEW_OFFSET.get(name)
    if fn is None:
        raise ValueError(f"no v1 n_predict rule for task {name!r}")
    return int(fn(int(src_len)))


def build_prompt_tokens(task, src: bytes) -> list[int]:
    """Raw token-ID prompt [BOS, task, payload bytes..., SEP] (no tokenizer)."""
    tok = task_token(task)
    return [BOS, tok] + [b & 0xFF for b in src] + [SEP]


# ---------------------------------------------------------------------------
# Backend client
# ---------------------------------------------------------------------------
class HoloVulkanBackend:
    """Router-side backend for a llama.cpp Vulkan server serving HOLOIO-1 GGUF."""

    def __init__(
        self,
        llama_url: str = "http://127.0.0.1:8080/completion",
        *,
        manifest: dict | None = None,
        manifest_slot: int = DEFAULT_MANIFEST_SLOT,
        model_sha: str = "",
        gguf_sha256: str | None = None,
        signer: ReceiptSigner | None = None,
        timeout: float = 60.0,
        expert: str = "holoio-1",
        payment: dict | None = None,
    ):
        self.llama_url = llama_url
        self.timeout = float(timeout)
        self.expert = expert
        self.model_sha = model_sha or sha256_hex(canonical_json_bytes({"unpinned": True}))
        self.gguf_sha256 = gguf_sha256
        self.payment = payment
        self.manifest = manifest or make_manifest(
            manifest_slot, self.model_sha, gguf_sha256, expert=expert
        )
        self.signer = signer or ReceiptSigner.from_seed(os.urandom(32), key_id="w7-vulkan-ephemeral")
        self.slot = int(self.manifest["slot"])
        self.f = self.manifest.get("f", F_VERSION)
        self.ds = self.signer

    # -- low level HTTP ---------------------------------------------------
    def _post_completion(self, body: dict) -> tuple[bytes, float, dict]:
        raw_req = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(
            self.llama_url,
            data=raw_req,
            headers={"Content-Type": "application/json"},
        )
        t0 = time.perf_counter()
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            raw = resp.read()
        elapsed = time.perf_counter() - t0
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"llama-server returned non-JSON ({type(exc).__name__})") from exc
        return raw, elapsed, parsed

    @staticmethod
    def parse_completion(parsed: dict) -> dict:
        raw_tokens = list(parsed.get("tokens", []))
        non_eos = [int(t) for t in raw_tokens if int(t) != EOS]
        out_bytes = bytes(t & 0xFF for t in non_eos)
        return {
            "tokens": non_eos,
            "raw_tokens": raw_tokens,
            "output_bytes": out_bytes,
            "output_hex": out_bytes.hex(),
            "output_sha": sha256_hex(out_bytes),
            "tokens_predicted": parsed.get("tokens_predicted"),
            "tokens_evaluated": parsed.get("tokens_evaluated"),
            "timings": parsed.get("timings"),
            "stop_type": parsed.get("stop_type"),
            "model": parsed.get("model"),
        }

    # -- receipt emission -------------------------------------------------
    def _headers(self, receipt_header: str) -> dict:
        m_sha = manifest_sha256(self.manifest)
        return {
            HEADER_NAME: receipt_header,
            MANIFEST_SLOT_HEADER: str(self.manifest["slot"]),
            MANIFEST_SHA_HEADER: m_sha,
            MANIFEST_F_HEADER: str(self.manifest.get("f", F_VERSION)),
        }

    def receipt_for_bytes(
        self,
        body_bytes: bytes,
        *,
        kind: str,
        input_bytes: bytes,
        output_bytes: bytes,
        payment: dict | None = None,
        verification: dict | None = None,
        extra: dict | None = None,
    ) -> tuple[dict, str, dict]:
        receipt = make_receipt(
            kind=kind,
            slot=self.slot,
            f=self.f,
            body_sha256=sha256_hex(body_bytes),
            input_sha256=sha256_hex(input_bytes),
            output_sha256=sha256_hex(output_bytes),
            model_sha=self.model_sha,
            manifest=self.manifest,
            signer=self.signer,
            payment=payment if payment is not None else self.payment,
            verification=verification,
            backend="amd_vulkan_llama_cpp",
            expert=self.expert,
            gguf_sha256=self.gguf_sha256,
            extra=extra,
        )
        header = self.signer.encode_header(receipt)
        return receipt, header, self._headers(header)

    def complete_tokens(
        self,
        prompt_tokens: list[int],
        n_predict: int,
        *,
        temperature: float = 0.0,
        top_k: int = 1,
        cache_prompt: bool = False,
        payment: dict | None = None,
    ) -> dict:
        """Send raw token IDs; return parsed result + receipt header over exact response body."""
        body = {
            "prompt": [int(t) for t in prompt_tokens],
            "n_predict": int(n_predict),
            "temperature": float(temperature),
            "top_k": int(top_k),
            "top_p": 1.0,
            "min_p": 0.0,
            "repeat_penalty": 1.0,
            "presence_penalty": 0.0,
            "frequency_penalty": 0.0,
            "cache_prompt": bool(cache_prompt),
            "stream": False,
            "n_probs": 0,
            "return_tokens": True,
        }
        raw, elapsed, parsed = self._post_completion(body)
        info = self.parse_completion(parsed)
        input_bytes = bytes(t & 0xFF for t in prompt_tokens if 0 <= int(t) < 256)
        receipt, header, headers = self.receipt_for_bytes(
            raw,
            kind="inference",
            input_bytes=input_bytes,
            output_bytes=info["output_bytes"],
            payment=payment,
            extra={
                "prompt_tokens_count": len(prompt_tokens),
                "generated_tokens_count": len(info["tokens"]),
                "generated_tokens": info["tokens"],
            },
        )
        return {
            "output_bytes": info["output_bytes"],
            "output_hex": info["output_hex"],
            "output_sha": info["output_sha"],
            "tokens": info["tokens"],
            "raw_tokens": info["raw_tokens"],
            "elapsed_s": elapsed,
            "timings": info["timings"],
            "tokens_predicted": info["tokens_predicted"],
            "tokens_evaluated": info["tokens_evaluated"],
            "prompt_tokens": list(prompt_tokens),
            "n_predict": int(n_predict),
            "response_body": raw,
            "receipt": receipt,
            "receipt_header": header,
            "headers": headers,
        }

    def run_task(
        self,
        task,
        src: bytes,
        *,
        max_new: int | None = None,
        payment: dict | None = None,
    ) -> dict:
        """Run a HOLOIO-1 v1 byte task via raw token IDs and emit a receipt."""
        name = task_name(task)
        prompt = build_prompt_tokens(name, src)
        if max_new is None:
            max_new = max_new_for_task(name, len(src))
        result = self.complete_tokens(prompt, max_new, payment=payment)
        result["task"] = name
        result["src"] = src
        return result

    def build_run_payload(
        self, result: dict, *, verification: dict | None = None, payment: dict | None = None
    ) -> dict:
        verification = verification or {"status": "unverified", "ref": None}
        payload = {
            "v": RUN_VERSION,
            "task": result.get("task"),
            "model": self.expert,
            "model_sha": self.model_sha,
            "gguf_sha256": self.gguf_sha256,
            "backend": "amd_vulkan_llama_cpp",
            "input_sha": sha256_hex(result.get("src", b"")),
            "output_sha": result["output_sha"],
            "output_hex": result["output_hex"],
            "output_len": len(result["output_bytes"]),
            "prompt_tokens": result["prompt_tokens"],
            "generated_tokens": result["tokens"],
            "tokens_predicted": result.get("tokens_predicted"),
            "timings": result.get("timings"),
            "f": self.f,
            "manifest": {
                "slot": self.manifest["slot"],
                "sha256": manifest_sha256(self.manifest),
                "f": self.manifest.get("f", F_VERSION),
            },
            "payment": payment if payment is not None else self.payment,
            "verification": verification,
        }
        return payload

    def emit_run_response(
        self,
        task,
        src: bytes,
        *,
        max_new: int | None = None,
        payment: dict | None = None,
    ) -> dict:
        result = self.run_task(task, src, max_new=max_new, payment=payment)
        payload = self.build_run_payload(result, payment=payment)
        body = canonical_json_bytes(payload)
        # Re-issue receipt so body hash commits the canonical /run payload bytes.
        receipt, header, headers = self.receipt_for_bytes(
            body,
            kind="inference",
            input_bytes=src,
            output_bytes=result["output_bytes"],
            payment=payment,
            verification=payload["verification"],
            extra={
                "prompt_tokens_count": len(result["prompt_tokens"]),
                "generated_tokens_count": len(result["tokens"]),
                "generated_tokens": result["tokens"],
            },
        )
        result.update({
            "payload": payload,
            "body": body,
            "receipt": receipt,
            "receipt_header": header,
            "headers": headers,
        })
        return result

    def verify_result_bytes(self, result: dict, expected_bytes: bytes) -> dict:
        """Attach independent exact-byte verification to an existing response receipt."""
        passed = result["output_bytes"] == expected_bytes
        ref = "exact-bytes:sha256:" + sha256_hex(expected_bytes)
        new_receipt = attach_verification(result["receipt"], passed=passed, ref=ref)
        new_header = self.signer.encode_header(new_receipt)
        return {
            "passed": passed,
            "ref": ref,
            "receipt": new_receipt,
            "receipt_header": new_header,
            "headers": self._headers(new_header),
        }


# ---------------------------------------------------------------------------
# HTTP router backend proxy (emits X-Holo-Receipt on every response)
# ---------------------------------------------------------------------------
class _Handler(BaseHTTPRequestHandler):
    server_version = "holoio-vulkan-backend/1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # quiet
        pass

    @property
    def backend(self) -> HoloVulkanBackend:
        return self.server.backend

    def _send_bytes(self, status: int, body: bytes, headers: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: int, obj: dict, headers: dict | None = None):
        self._send_bytes(status, canonical_json_bytes(obj), headers)

    def _payment_from(self, body: dict | None):
        hdr = self.headers.get("X-Holo-Payment")
        if hdr:
            return {"method": "header", "value": hdr}
        if isinstance(body, dict) and isinstance(body.get("payment"), dict):
            return body["payment"]
        return None

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path not in ("/health", "/v1/models"):
            return self._send_json(404, {"error": "not found"})
        backend = self.backend
        payload = {
            "ok": True,
            "model": backend.expert,
            "model_sha": backend.model_sha,
            "gguf_sha256": backend.gguf_sha256,
            "backend": "amd_vulkan_llama_cpp",
            "manifest": {
                "slot": backend.manifest["slot"],
                "sha256": manifest_sha256(backend.manifest),
                "f": backend.manifest.get("f", F_VERSION),
                "experts": backend.manifest.get("experts", []),
            },
            "f": backend.f,
        }
        body = canonical_json_bytes(payload)
        receipt, header, headers = backend.receipt_for_bytes(
            body,
            kind="rpc",
            input_bytes=b"",
            output_bytes=b"",
            payment=None,
            verification={"status": "unverified", "ref": None},
        )
        self._send_bytes(200, body, headers)

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path not in ("/run", "/completion", "/v1/completion"):
            return self._send_json(404, {"error": "not found"})
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if n <= 0 or n > 1_048_576:
                raise ValueError("bad Content-Length")
            body = json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            return self._send_json(400, {"error": f"bad request: {type(exc).__name__}: {exc}"})
        backend = self.backend
        try:
            payment = self._payment_from(body)
            if path == "/run":
                src = bytes.fromhex(str(body["src_hex"]).strip())
                task = body.get("task", "echo")
                max_new = body.get("max_new", body.get("n_predict"))
                result = backend.emit_run_response(task, src, max_new=max_new, payment=payment)
                self._send_bytes(200, result["body"], result["headers"])
                return
            # raw token-ID passthrough /completion, receipt commits exact upstream body
            if "prompt" not in body:
                raise ValueError("missing prompt token IDs")
            prompt = body["prompt"]
            if not isinstance(prompt, list):
                raise ValueError("prompt must be list of token IDs")
            n_predict = int(body.get("n_predict", 16))
            result = backend.complete_tokens(prompt, n_predict, payment=payment)
            self._send_bytes(200, result["response_body"], result["headers"])
        except Exception as exc:  # noqa: BLE001
            self._send_json(400, {"error": f"{type(exc).__name__}: {exc}"})


def make_server(backend: HoloVulkanBackend, host: str = "127.0.0.1", port: int = 8081):
    """Create an HTTP router backend server emitting X-Holo-Receipt headers."""
    srv = ThreadingHTTPServer((host, int(port)), _Handler)
    srv.backend = backend
    return srv


def serve_in_thread(backend: HoloVulkanBackend, host: str = "127.0.0.1", port: int = 0):
    """Start proxy on a background thread; returns (server, thread, base_url)."""
    srv = make_server(backend, host, port)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    base = f"http://{host}:{srv.server_address[1]}"
    return srv, th, base


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _load_or_make_manifest(args) -> dict:
    if getattr(args, "manifest", None):
        return load_manifest(args.manifest)
    return make_manifest(
        getattr(args, "manifest_slot", 0),
        getattr(args, "model_sha", ""),
        getattr(args, "gguf_sha256", None),
        expert=getattr(args, "expert", "holoio-1"),
    )


def _signer_from_args(args) -> ReceiptSigner:
    if getattr(args, "key_file", None):
        return ReceiptSigner.from_key_file(args.key_file, alg=getattr(args, "sig_alg", None))
    seed = getattr(args, "key_seed", None) or os.environ.get("HOLO_VULKAN_KEY_SEED", "w7-vulkan-test-key")
    return ReceiptSigner.from_seed(seed, key_id=getattr(args, "key_id", "w7-vulkan"), alg=getattr(args, "sig_alg", None))


def _backend_from_args(args) -> HoloVulkanBackend:
    manifest = _load_or_make_manifest(args)
    signer = _signer_from_args(args)
    return HoloVulkanBackend(
        getattr(args, "llama_url", "http://127.0.0.1:8080/completion"),
        manifest=manifest,
        signer=signer,
        model_sha=getattr(args, "model_sha", "") or manifest["experts"][0].get("model_sha", ""),
        gguf_sha256=getattr(args, "gguf_sha256", None),
        timeout=getattr(args, "timeout", 60.0),
        expert=getattr(args, "expert", "holoio-1"),
    )


def main(argv=None):
    ap = argparse.ArgumentParser(description="HOLOIO Vulkan/GGUF serving backend with X-Holo-Receipt")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add_common(p):
        p.add_argument("--manifest", default=None, help="manifest(S) JSON path")
        p.add_argument("--manifest-slot", type=int, default=DEFAULT_MANIFEST_SLOT)
        p.add_argument("--model-sha", default="")
        p.add_argument("--gguf-sha256", default=None)
        p.add_argument("--expert", default="holoio-1")
        p.add_argument("--key-file", default=None)
        p.add_argument("--key-seed", default="w7-vulkan-test-key")
        p.add_argument("--key-id", default="w7-vulkan")
        p.add_argument("--sig-alg", default=None, choices=[None, "ed25519", "hmac-sha256"])

    p_man = sub.add_parser("manifest", help="emit canonical manifest(S) JSON")
    add_common(p_man)
    p_man.add_argument("--out", default=None)

    p_cmp = sub.add_parser("complete", help="run one v1 task via llama-server and emit receipt")
    add_common(p_cmp)
    p_cmp.add_argument("--llama-url", default="http://127.0.0.1:8080/completion")
    p_cmp.add_argument("--task", default="echo")
    p_cmp.add_argument("--src-hex", required=True)
    p_cmp.add_argument("--max-new", type=int, default=None)
    p_cmp.add_argument("--expected-hex", default=None, help="if set, attach exact-byte verification")
    p_cmp.add_argument("--timeout", type=float, default=60.0)

    p_srv = sub.add_parser("serve", help="HTTP proxy emitting X-Holo-Receipt headers")
    add_common(p_srv)
    p_srv.add_argument("--llama-url", default="http://127.0.0.1:8080/completion")
    p_srv.add_argument("--host", default="127.0.0.1")
    p_srv.add_argument("--port", type=int, default=8081)
    p_srv.add_argument("--timeout", type=float, default=60.0)

    p_dec = sub.add_parser("decode", help="decode/verify an X-Holo-Receipt header")
    p_dec.add_argument("--header", required=True)
    p_dec.add_argument("--public-key-hex", default=None)
    p_dec.add_argument("--hmac-key", default=None)

    args = ap.parse_args(argv)

    if args.cmd == "manifest":
        m = _load_or_make_manifest(args)
        out = {"manifest": m, "manifest_sha256": manifest_sha256(m)}
        text = json.dumps(out, indent=1, sort_keys=True)
        if args.out:
            Path(args.out).parent.mkdir(parents=True, exist_ok=True)
            Path(args.out).write_text(text + "\n")
        print(text)
        return 0

    if args.cmd == "complete":
        backend = _backend_from_args(args)
        result = backend.emit_run_response(args.task, bytes.fromhex(args.src_hex), max_new=args.max_new)
        receipt = result["receipt"]
        header = result["receipt_header"]
        verified = None
        if args.expected_hex is not None:
            verified = backend.verify_result_bytes(result, bytes.fromhex(args.expected_hex))
            receipt = verified["receipt"]
            header = verified["receipt_header"]
        out = {
            "ok": True,
            "output_hex": result["output_hex"],
            "output_sha": result["output_sha"],
            "task": result["task"],
            "elapsed_s": round(result["elapsed_s"], 6),
            "tokens": result["tokens"],
            "payload": result["payload"],
            "receipt": receipt,
            "receipt_header": header,
            "verify": verified and {"passed": verified["passed"], "ref": verified["ref"]},
            "public_key_hex": backend.signer.public_key_hex,
            "sig_alg": backend.signer.alg,
            "manifest_sha256": manifest_sha256(backend.manifest),
            "manifest_slot": backend.manifest["slot"],
            "f": backend.f,
        }
        print(json.dumps(out, indent=1, sort_keys=True))
        return 0

    if args.cmd == "serve":
        backend = _backend_from_args(args)
        srv = make_server(backend, args.host, args.port)
        print(json.dumps({
            "event": "listening", "url": f"http://{args.host}:{args.port}",
            "llama_url": backend.llama_url, "manifest_slot": backend.manifest["slot"],
            "manifest_sha256": manifest_sha256(backend.manifest), "f": backend.f,
            "sig_alg": backend.signer.alg, "public_key_hex": backend.signer.public_key_hex,
        }), flush=True)
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            srv.server_close()
        return 0

    if args.cmd == "decode":
        receipt, err = verify_receipt(args.header, public_key_hex=args.public_key_hex, hmac_key=args.hmac_key)
        print(json.dumps({"ok": err is None, "error": err, "receipt": receipt}, indent=1, sort_keys=True))
        return 0 if err is None else 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
