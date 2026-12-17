"""X-Holo-Receipt: one signed receipt header for inference and x402 RPC.

REBUILD v0.1 order 1 & 5:

* The aichat.fyi gateway and the holo-gw x402 RPC gateway emit the *same*
  ``X-Holo-Receipt`` header schema carrying the three SPEC section 0 fields
  plus the rule-fork version:
      payment       demand signal only (never truth, never router trust)
      verification  independent verify ref (the only input to training/trust)
      slot          finalized Solana slot fixing the eligible manifest
      f             manifest rule function version (rule-fork visibility)
  A compact receipt also carries the call id, kind ("inference" | "rpc") and
  a sha256 body commitment for the served result.

* Header value format (single ASCII header, no whitespace/newlines)::

      hr1.<key_id>.<base64url(canonical-json(receipt))>.<base64url(HMAC-SHA256)>

  ``canonical-json`` is sorted-key, separator-tight UTF-8 JSON.  The MAC
  covers ``hr1.<key_id>.<payload_b64>``.  Decoding rejects non-canonical
  payloads, unknown key ids, malformed fields and bad MACs in constant time.

* Mock gateways:
    - ``MockAichatGateway``: GET /v1/models = manifest(S) filtered to canonical
      experts; POST /v1/inference routes over canonical experts with an Arrow
      stub (gating first, trust weighting after gating) and returns
      ``X-Holo-Receipt``.  Payment is optional: micro-PoW or a mock x402 proof
      fills ``payment`` only; ``verification`` stays separate and unverified.
      Models not in the manifest are dropped from /v1/models and rejected.
    - ``MockHoloGw``: POST /rpc (x402 paid RPC) emits the identical header
      schema with kind="rpc", supports Idempotency-Key replay without double
      charging, and rejects replayed x402 proofs.

* Trust/training helpers prove payment never affects trust: only a separate
  verification ref with status "verified" (and not known-wrong) feeds trust or
  training.  A paid-but-wrong receipt is rejected.

This module is self-contained (stdlib only) and is the integration hook for
the real aichat/holo-gw issuers: they import ``ReceiptSigner``,
``make_receipt``, ``canonical_experts`` and ``arrow_route_stub``.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import json
import re
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

HEADER_NAME = "X-Holo-Receipt"
HEADER_PREFIX = "hr1"
RECEIPT_VERSION = "holo/receipt/1"
F_VERSION = "holo-f/1"
MAX_HEADER_BYTES = 1024

KINDS = ("inference", "rpc")
PAYMENT_METHODS = ("micro_pow", "x402")
VERIFY_STATUSES = ("unverified", "pending", "verified", "failed")

_F_RE = re.compile(r"^holo-f/[0-9]+$")
_KEY_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_B64U_RE = re.compile(r"^[A-Za-z0-9_-]*$")


class ReceiptError(ValueError):
    """Base error for receipt codec/schema failures."""


class PaymentError(ReceiptError):
    """Payment proof invalid or replayed (HTTP 402 at the mock gateways)."""


class ManifestError(ReceiptError):
    """Manifest is malformed or a model is not eligible."""


# ---------------------------------------------------------------------------
# Canonical encoding + hashing
# ---------------------------------------------------------------------------

def canonical_json(obj: Any) -> str:
    """Deterministic JSON: sorted keys, tight separators, no NaN/Infinity."""
    return json.dumps(
        obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def canonical_bytes(obj: Any) -> bytes:
    return canonical_json(obj).encode("utf-8")


def sha256_hex(data: Any) -> str:
    """Hex sha256 of bytes/str, or canonical JSON of any other object."""
    if isinstance(data, bytes):
        raw = data
    elif isinstance(data, str):
        raw = data.encode("utf-8")
    else:
        raw = canonical_bytes(data)
    return hashlib.sha256(raw).hexdigest()


# ---------------------------------------------------------------------------
# Receipt schema
# ---------------------------------------------------------------------------

def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def validate_payment(payment: Any) -> Optional[dict]:
    """Validate optional demand-signal payment.  Never used for trust."""
    if payment is None:
        return None
    if not isinstance(payment, dict):
        raise ReceiptError("payment must be null or an object")
    method = payment.get("method")
    if method not in PAYMENT_METHODS:
        raise ReceiptError(f"unknown payment method: {method!r}")

    if method == "micro_pow":
        if set(payment) != {"method", "challenge", "nonce", "bits"}:
            raise ReceiptError("micro_pow payment fields mismatch")
        if not isinstance(payment["challenge"], str) or not _HEX64_RE.match(payment["challenge"]):
            raise ReceiptError("micro_pow challenge must be 64 lowercase hex chars")
        if not _is_int(payment["nonce"]) or payment["nonce"] < 0:
            raise ReceiptError("micro_pow nonce must be a non-negative int")
        if not _is_int(payment["bits"]) or not (1 <= payment["bits"] <= 24):
            raise ReceiptError("micro_pow bits must be 1..24")
        return payment

    # x402 mock: method/tx/payer/amount/resource
    if set(payment) != {"method", "tx", "payer", "amount", "resource"}:
        raise ReceiptError("x402 payment fields mismatch")
    for field in ("tx", "payer", "resource"):
        value = payment[field]
        if not isinstance(value, str) or not value or len(value) > 128:
            raise ReceiptError(f"x402 {field} must be a non-empty string <=128 chars")
    amount = payment["amount"]
    if not isinstance(amount, str) or not amount.isdigit() or len(amount) > 18:
        raise ReceiptError("x402 amount must be a decimal string")
    return payment


def validate_verification(verification: Any) -> dict:
    """Validate the independent verification field (separate from payment)."""
    if not isinstance(verification, dict):
        raise ReceiptError("verification must be an object")
    if set(verification) != {"status", "ref"}:
        raise ReceiptError("verification fields must be exactly status,ref")
    status = verification["status"]
    ref = verification["ref"]
    if status not in VERIFY_STATUSES:
        raise ReceiptError(f"unknown verification status: {status!r}")
    if ref is not None:
        if not isinstance(ref, str) or not ref or len(ref) > 256:
            raise ReceiptError("verification ref must be null or a non-empty string <=256")
    if status in ("verified", "failed") and not ref:
        raise ReceiptError(f"verification status {status} requires a verify ref")
    if status == "unverified" and ref is not None:
        raise ReceiptError("unverified receipt must have verification ref null")
    return verification


def validate_receipt(receipt: Any) -> dict:
    """Strict single-schema validation for inference and RPC receipts."""
    if not isinstance(receipt, dict):
        raise ReceiptError("receipt must be an object")
    required = {"v", "kind", "id", "slot", "f", "body", "payment", "verification"}
    if set(receipt) != required:
        missing = sorted(required - set(receipt))
        extra = sorted(set(receipt) - required)
        raise ReceiptError(f"receipt fields mismatch; missing={missing} extra={extra}")
    if receipt["v"] != RECEIPT_VERSION:
        raise ReceiptError(f"unsupported receipt schema version: {receipt['v']!r}")
    kind = receipt["kind"]
    if kind not in KINDS:
        raise ReceiptError(f"kind must be one of {KINDS}, got {kind!r}")
    rid = receipt["id"]
    if not isinstance(rid, str) or not rid or len(rid) > 128:
        raise ReceiptError("receipt id must be a non-empty string <=128 chars")
    slot = receipt["slot"]
    if not _is_int(slot) or slot < 0:
        raise ReceiptError("slot must be a non-negative finalized integer")
    fver = receipt["f"]
    if not isinstance(fver, str) or not _F_RE.match(fver):
        raise ReceiptError(f"f must look like holo-f/<n>, got {fver!r}")
    body = receipt["body"]
    if not isinstance(body, str) or not _HEX64_RE.match(body):
        raise ReceiptError("body must be a 64-char lowercase sha256 hex digest")
    validate_payment(receipt["payment"])
    validate_verification(receipt["verification"])
    return receipt


def make_receipt(
    kind: str,
    receipt_id: str,
    slot: int,
    body: str,
    f: str = F_VERSION,
    payment: Any = None,
    verification: Any = None,
) -> dict:
    """Build and validate a receipt.  Verification defaults to unverified."""
    if verification is None:
        verification = {"status": "unverified", "ref": None}
    receipt = {
        "v": RECEIPT_VERSION,
        "kind": kind,
        "id": receipt_id,
        "slot": slot,
        "f": f,
        "body": body,
        "payment": payment,
        "verification": verification,
    }
    return validate_receipt(receipt)


def attach_verification(receipt: Mapping[str, Any], status: str, ref: Optional[str]) -> dict:
    """Return a copy with a new verification field; payment/body untouched."""
    updated = copy.deepcopy(dict(receipt))
    updated["verification"] = {"status": status, "ref": ref}
    return validate_receipt(updated)


# ---------------------------------------------------------------------------
# Compact single-header codec: hr1.<kid>.<payload_b64>.<mac_b64>
# ---------------------------------------------------------------------------

def _b64u_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64u_decode(text: str) -> bytes:
    if not isinstance(text, str) or not text or not _B64U_RE.match(text):
        raise ReceiptError("header payload is not valid base64url")
    padded = text + "=" * (-len(text) % 4)
    try:
        return base64.urlsafe_b64decode(padded.encode("ascii"))
    except Exception as exc:  # pragma: no cover - defensive
        raise ReceiptError("header payload is not valid base64url") from exc


class ReceiptSigner:
    """HMAC-SHA256 signer/verifier for X-Holo-Receipt values."""

    def __init__(self, key: Any, key_id: str = "node-1"):
        if isinstance(key, str):
            key = key.encode("utf-8")
        if not isinstance(key, (bytes, bytearray)) or len(key) < 8:
            raise ReceiptError("signing key must be bytes/str of at least 8 bytes")
        if not isinstance(key_id, str) or not _KEY_ID_RE.match(key_id):
            raise ReceiptError("key_id must match [A-Za-z0-9_-]{1,32} (no dots)")
        self.key = bytes(key)
        self.key_id = key_id

    def _mac(self, signing_input: str) -> bytes:
        return hmac.new(self.key, signing_input.encode("ascii"), hashlib.sha256).digest()

    def encode(self, receipt: Mapping[str, Any]) -> str:
        """Validate and encode a receipt as a compact header value."""
        validate_receipt(receipt)
        payload_b64 = _b64u_encode(canonical_bytes(dict(receipt)))
        signing_input = f"{HEADER_PREFIX}.{self.key_id}.{payload_b64}"
        mac_b64 = _b64u_encode(self._mac(signing_input))
        header = f"{signing_input}.{mac_b64}"
        if len(header.encode("ascii")) > MAX_HEADER_BYTES:
            raise ReceiptError(f"receipt header exceeds {MAX_HEADER_BYTES} bytes")
        return header

    def decode(self, header_value: str) -> dict:
        """Parse, validate canonical form and verify MAC; return receipt dict."""
        if not isinstance(header_value, str):
            raise ReceiptError("header value must be a string")
        if len(header_value.encode("utf-8", "ignore")) > MAX_HEADER_BYTES:
            raise ReceiptError("receipt header too large")
        if any(ch in header_value for ch in "\r\n\t ") or not header_value.isascii():
            raise ReceiptError("receipt header must be single-line ASCII")
        parts = header_value.split(".")
        if len(parts) != 4:
            raise ReceiptError("receipt header must have 4 dot-separated parts")
        prefix, kid, payload_b64, mac_b64 = parts
        if prefix != HEADER_PREFIX:
            raise ReceiptError(f"unsupported receipt header prefix: {prefix!r}")
        if kid != self.key_id:
            raise ReceiptError(f"unknown receipt key id: {kid!r}")
        payload = _b64u_decode(payload_b64)
        got_mac = _b64u_decode(mac_b64)
        signing_input = f"{prefix}.{kid}.{payload_b64}"
        expected_mac = self._mac(signing_input)
        if not hmac.compare_digest(got_mac, expected_mac):
            raise ReceiptError("receipt MAC verification failed")
        try:
            receipt = json.loads(payload.decode("utf-8"))
        except Exception as exc:
            raise ReceiptError("receipt payload is not UTF-8 JSON") from exc
        if canonical_bytes(receipt) != payload:
            raise ReceiptError("receipt payload is not canonically encoded")
        return validate_receipt(receipt)


def encode_receipt(receipt: Mapping[str, Any], key: Any, key_id: str = "node-1") -> str:
    return ReceiptSigner(key, key_id).encode(receipt)


def decode_receipt(header_value: str, keys: Any, key_id: Optional[str] = None) -> dict:
    """Decode with a ReceiptSigner, a single key, or a {key_id: key} mapping."""
    if isinstance(keys, ReceiptSigner):
        return keys.decode(header_value)
    if isinstance(keys, Mapping):
        parts = header_value.split(".") if isinstance(header_value, str) else []
        kid = parts[1] if len(parts) == 4 else (key_id or "")
        if kid not in keys:
            raise ReceiptError(f"unknown receipt key id: {kid!r}")
        return ReceiptSigner(keys[kid], kid).decode(header_value)
    if key_id is None:
        parts = header_value.split(".") if isinstance(header_value, str) else []
        if len(parts) != 4:
            raise ReceiptError("receipt header must have 4 dot-separated parts")
        key_id = parts[1]
    return ReceiptSigner(keys, key_id).decode(header_value)


# ---------------------------------------------------------------------------
# Manifest(S): canonical experts only
# ---------------------------------------------------------------------------

def canonical_experts(manifest: Mapping[str, Any]) -> List[dict]:
    """Return manifest experts that are canonical and fully hashed.

    Unverified / retired / missing-hash experts are gated out before any
    routing, listing or trust weighting.  Order is deterministic (id sort).
    """
    if not isinstance(manifest, Mapping):
        raise ManifestError("manifest must be an object")
    if not _is_int(manifest.get("slot")) or manifest["slot"] < 0:
        raise ManifestError("manifest.slot must be a non-negative finalized int")
    fver = manifest.get("f", F_VERSION)
    if not isinstance(fver, str) or not _F_RE.match(fver):
        raise ManifestError(f"manifest.f invalid: {fver!r}")
    experts = manifest.get("experts")
    if not isinstance(experts, list):
        raise ManifestError("manifest.experts must be a list")
    eligible: List[dict] = []
    seen = set()
    for expert in experts:
        if not isinstance(expert, Mapping):
            raise ManifestError("manifest expert must be an object")
        eid = expert.get("id")
        if not isinstance(eid, str) or not eid:
            raise ManifestError("manifest expert id required")
        if eid in seen:
            raise ManifestError(f"duplicate manifest expert id: {eid}")
        seen.add(eid)
        if not expert.get("canonical", False):
            continue
        if not isinstance(expert.get("adapter_hash"), str) or not expert["adapter_hash"]:
            continue
        if not isinstance(expert.get("base_hash"), str) or not expert["base_hash"]:
            continue
        eligible.append(dict(expert))
    eligible.sort(key=lambda e: e["id"])
    return eligible


def manifest_digest(manifest: Mapping[str, Any]) -> str:
    """Deterministic hash of the canonical projection of manifest(S)."""
    projection = {
        "slot": manifest["slot"],
        "f": manifest.get("f", F_VERSION),
        "experts": canonical_experts(manifest),
    }
    return sha256_hex(projection)


def _noncanonical_ids(manifest: Mapping[str, Any]) -> List[str]:
    canonical_ids = {e["id"] for e in canonical_experts(manifest)}
    out = []
    for expert in manifest.get("experts", []):
        if isinstance(expert, Mapping) and expert.get("id") not in canonical_ids:
            out.append(str(expert.get("id")))
    return sorted(out)


# ---------------------------------------------------------------------------
# Arrow stub over manifest experts (gating first, trust weighting after)
# ---------------------------------------------------------------------------

def _deterministic_vector(seed: str, dim: int = 16) -> List[float]:
    values: List[float] = []
    counter = 0
    while len(values) < dim:
        digest = hashlib.sha256(f"{seed}:{counter}".encode("utf-8")).digest()
        for i in range(0, len(digest), 2):
            if len(values) >= dim:
                break
            raw = int.from_bytes(digest[i:i + 2], "big")
            values.append((raw / 65535.0) * 2.0 - 1.0)
        counter += 1
    return values


def arrow_route_stub(
    prompt: str,
    manifest: Mapping[str, Any],
    top_k: int = 2,
    dim: int = 16,
) -> dict:
    """Simplified Arrow routing over canonical manifest experts.

    Prototype per expert = deterministic pseudo-vector seeded by id+adapter_hash
    (stand-in for the top right singular vector of B*A).  Score = |x . v| *
    trust, only after the manifest canonical gate.  Top-k softmax weights.
    """
    candidates = canonical_experts(manifest)
    gated_out = _noncanonical_ids(manifest)
    if not candidates:
        raise ManifestError("no canonical experts available for routing")
    x = _deterministic_vector(f"prompt:{prompt}", dim)
    scored: List[Tuple[float, str, dict]] = []
    for expert in candidates:
        proto = _deterministic_vector(
            f"arrow:{expert['id']}:{expert.get('adapter_hash', '')}", dim
        )
        raw_score = abs(sum(a * b for a, b in zip(x, proto)))
        trust = float(expert.get("trust", 0.0))
        if trust < 0.0:
            trust = 0.0
        effective = raw_score * trust
        scored.append((effective, expert["id"], expert))
    scored.sort(key=lambda item: (-item[0], item[1]))
    k = max(1, min(int(top_k), len(scored)))
    selected = scored[:k]
    max_score = max(item[0] for item in selected)
    exp_scores = []
    for effective, _, _ in selected:
        # temperature 0.25 keeps routing decisive for small score spreads
        exp_scores.append(2.718281828459045 ** ((effective - max_score) / 0.25))
    total = sum(exp_scores) or 1.0
    weights = {
        selected[i][1]: exp_scores[i] / total for i in range(len(selected))
    }
    score_map = {eid: eff for eff, eid, _ in scored}
    return {
        "method": "arrow_stub+trust",
        "expert": selected[0][1],
        "weights": weights,
        "scores": score_map,
        "candidates": [e["id"] for e in candidates],
        "gated_out": gated_out,
    }


# ---------------------------------------------------------------------------
# Mock payments (fill payment only; never truth, never trust)
# ---------------------------------------------------------------------------

def micro_pow_challenge(method: str, path: str, body: Any) -> str:
    """Challenge derived from the exact call being paid for."""
    return sha256_hex(
        {"method": method.upper(), "path": path, "body": body}
    )


def _pow_ok(challenge: str, nonce: int, bits: int) -> bool:
    digest = hashlib.sha256(f"{challenge}:{nonce}".encode("ascii")).digest()
    return int.from_bytes(digest, "big") < (1 << (256 - bits))


def solve_micro_pow(challenge: str, bits: int = 8, max_nonce: int = 10_000_000) -> int:
    """Find a nonce whose sha256(challenge:nonce) has `bits` leading zero bits."""
    if not _HEX64_RE.match(challenge):
        raise PaymentError("micro_pow challenge must be 64 lowercase hex chars")
    if not _is_int(bits) or not (1 <= bits <= 24):
        raise PaymentError("micro_pow bits must be 1..24")
    for nonce in range(max_nonce):
        if _pow_ok(challenge, nonce, bits):
            return nonce
    raise PaymentError("micro_pow nonce search exhausted")


class MockX402:
    """In-memory mock x402 facilitator: issue one-time proofs, track charges."""

    def __init__(self) -> None:
        self._issued: Dict[str, dict] = {}
        self._used: set = set()
        self.charges: List[dict] = []
        self._seq = 0

    def pay(self, resource: str, payer: str = "0xmockpayer", amount: str = "1000") -> str:
        self._seq += 1
        payment = {
            "method": "x402",
            "tx": f"mocktx-{self._seq:04d}",
            "payer": payer,
            "amount": str(amount),
            "resource": resource,
        }
        validate_payment(payment)
        token = "x402." + _b64u_encode(canonical_bytes(payment))
        self._issued[token] = payment
        return token

    def verify_and_consume(self, token: str, resource: str) -> dict:
        payment = self._issued.get(token)
        if payment is None:
            raise PaymentError("unknown x402 proof")
        if payment["resource"] != resource:
            raise PaymentError("x402 proof resource mismatch")
        if token in self._used:
            raise PaymentError("x402 proof replay")
        self._used.add(token)
        paid = copy.deepcopy(payment)
        self.charges.append(paid)
        return paid


def _header(headers: Optional[Mapping[str, Any]], name: str) -> Optional[str]:
    if not headers:
        return None
    lower = name.lower()
    for key, value in headers.items():
        if str(key).lower() == lower:
            return None if value is None else str(value)
    return None


def _parse_micro_pow_header(value: str) -> Tuple[int, int]:
    parts = value.strip().split(":")
    if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
        raise PaymentError("X-Holo-MicroPoW must be '<nonce>:<bits>'")
    nonce, bits = int(parts[0]), int(parts[1])
    if bits < 1 or bits > 24:
        raise PaymentError("micro_pow bits must be 1..24")
    return nonce, bits


class MockResponse:
    """Tiny requests-like response object for the mock gateways."""

    def __init__(self, status: int, headers: Optional[dict] = None, body: Any = None):
        self.status = status
        self.headers = dict(headers or {})
        self.body = body

    def header(self, name: str) -> Optional[str]:
        return _header(self.headers, name)

    @property
    def receipt_header(self) -> Optional[str]:
        return self.header(HEADER_NAME)

    def receipt(self, signer: ReceiptSigner) -> Optional[dict]:
        header = self.receipt_header
        return signer.decode(header) if header is not None else None

    def __repr__(self) -> str:  # pragma: no cover - debug helper
        return f"MockResponse(status={self.status}, headers={self.headers!r}, body={self.body!r})"


def _error(status: int, code: str, detail: str = "") -> MockResponse:
    body: Dict[str, Any] = {"error": code}
    if detail:
        body["detail"] = detail
    return MockResponse(status, {}, body)


# ---------------------------------------------------------------------------
# Mock aichat.fyi gateway (router + receipt issuer)
# ---------------------------------------------------------------------------

class MockAichatGateway:
    """Manifest-driven /v1 gateway that emits X-Holo-Receipt on inference."""

    INFERENCE_PATHS = ("/v1/inference", "/v1/chat/completions")

    def __init__(
        self,
        manifest: Mapping[str, Any],
        signer: ReceiptSigner,
        x402: Optional[MockX402] = None,
        micro_pow_bits: int = 8,
        top_k: int = 2,
    ) -> None:
        if not _is_int(micro_pow_bits) or not (1 <= micro_pow_bits <= 24):
            raise ReceiptError("micro_pow_bits must be 1..24")
        self.manifest = copy.deepcopy(dict(manifest))
        self.signer = signer
        self.x402 = x402 if x402 is not None else MockX402()
        self.micro_pow_bits = micro_pow_bits
        self.top_k = top_k
        self._seq = 0
        self._idem: Dict[str, dict] = {}
        self._used_pow: set = set()

    # -- manifest surface ---------------------------------------------------
    def get_models(self) -> MockResponse:
        return self.request("GET", "/v1/models")

    def manifest_payload(self) -> dict:
        slot = self.manifest["slot"]
        fver = self.manifest.get("f", F_VERSION)
        experts = canonical_experts(self.manifest)
        data = [
            {
                "id": e["id"],
                "object": "model",
                "owned_by": "holoio-swarm",
                "adapter_hash": e["adapter_hash"],
                "base_hash": e["base_hash"],
                "parent": e.get("parent"),
                "domain": e.get("domain"),
                "trust": float(e.get("trust", 0.0)),
            }
            for e in experts
        ]
        return {
            "object": "list",
            "manifest_slot": slot,
            "f": fver,
            "manifest_digest": manifest_digest(self.manifest),
            "data": data,
        }

    # -- request entry points ----------------------------------------------
    def post_inference(self, body: Mapping[str, Any], headers: Optional[Mapping[str, Any]] = None) -> MockResponse:
        return self.request("POST", "/v1/inference", body, headers)

    def request(
        self,
        method: str,
        path: str,
        body: Optional[Mapping[str, Any]] = None,
        headers: Optional[Mapping[str, Any]] = None,
    ) -> MockResponse:
        method_u = method.upper()
        if path == "/v1/models":
            if method_u != "GET":
                return _error(405, "method_not_allowed")
            slot = self.manifest["slot"]
            fver = self.manifest.get("f", F_VERSION)
            payload = self.manifest_payload()
            return MockResponse(
                200,
                {
                    "X-Holo-Manifest-Slot": str(slot),
                    "X-Holo-F": str(fver),
                    "X-Holo-Manifest-Digest": payload["manifest_digest"],
                },
                payload,
            )
        if path not in self.INFERENCE_PATHS:
            return _error(404, "not_found")
        if method_u != "POST":
            return _error(405, "method_not_allowed")
        if not isinstance(body, Mapping):
            return _error(400, "invalid_body", "JSON object required")
        return self._inference(path, dict(body), headers)

    # -- inference ----------------------------------------------------------
    def _inference(
        self, path: str, body: dict, headers: Optional[Mapping[str, Any]]
    ) -> MockResponse:
        prompt = body.get("prompt")
        if not isinstance(prompt, str) or not prompt:
            return _error(400, "prompt_required", "non-empty prompt string required")

        manifest_slot = self.manifest["slot"]
        fver = self.manifest.get("f", F_VERSION)
        eligible = canonical_experts(self.manifest)
        eligible_by_id = {e["id"]: e for e in eligible}

        requested_model = body.get("model")
        if requested_model is not None:
            if not isinstance(requested_model, str) or requested_model not in eligible_by_id:
                return MockResponse(
                    404,
                    {"X-Holo-Manifest-Slot": str(manifest_slot), "X-Holo-F": str(fver)},
                    {"error": "model_not_in_manifest", "model": requested_model},
                )
            gated_out = _noncanonical_ids(self.manifest)
            route = {
                "method": "pinned_manifest_expert",
                "expert": requested_model,
                "weights": {requested_model: 1.0},
                "scores": {},
                "candidates": [e["id"] for e in eligible],
                "gated_out": gated_out,
            }
        else:
            try:
                route = arrow_route_stub(prompt, self.manifest, top_k=self.top_k)
            except ManifestError as exc:
                return MockResponse(
                    503,
                    {"X-Holo-Manifest-Slot": str(manifest_slot), "X-Holo-F": str(fver)},
                    {"error": "no_canonical_experts", "detail": str(exc)},
                )

        idem_key = _header(headers, "Idempotency-Key")
        body_digest = sha256_hex(body)
        if idem_key:
            cached = self._idem.get(idem_key)
            if cached is not None:
                if cached["body_digest"] != body_digest:
                    return _error(409, "idempotency_conflict")
                replay_headers = dict(cached["response"].headers)
                replay_headers["X-Holo-Idempotent-Replay"] = "true"
                return MockResponse(
                    cached["response"].status,
                    replay_headers,
                    copy.deepcopy(cached["response"].body),
                )

        try:
            payment = self._resolve_payment(path, body, headers)
        except PaymentError as exc:
            return MockResponse(
                402,
                {"X-Holo-Payment-Error": str(exc)},
                {"error": "payment_required", "detail": str(exc)},
            )

        self._seq += 1
        call_id = f"inference-{self._seq:04d}"
        expert_id = route["expert"]
        prompt_digest = sha256_hex(prompt)[:12]
        response_body = {
            "id": call_id,
            "object": "chat.completion",
            "model": expert_id,
            "manifest_slot": manifest_slot,
            "f": fver,
            "output": f"[{expert_id}] mock completion for prompt {prompt_digest}",
            "route": route,
        }
        body_hash = sha256_hex(response_body)
        receipt = make_receipt(
            kind="inference",
            receipt_id=call_id,
            slot=manifest_slot,
            body=body_hash,
            f=fver,
            payment=payment,
            verification={"status": "unverified", "ref": None},
        )
        header_value = self.signer.encode(receipt)
        response = MockResponse(
            200,
            {
                HEADER_NAME: header_value,
                "X-Holo-Manifest-Slot": str(manifest_slot),
                "X-Holo-F": str(fver),
            },
            response_body,
        )
        if idem_key:
            self._idem[idem_key] = {
                "body_digest": body_digest,
                "response": copy.deepcopy(response),
            }
        return response

    def _resolve_payment(
        self, path: str, body: dict, headers: Optional[Mapping[str, Any]]
    ) -> Optional[dict]:
        pow_header = _header(headers, "X-Holo-MicroPoW")
        x402_header = _header(headers, "X-Holo-X402")
        if pow_header is not None and x402_header is not None:
            raise PaymentError("provide at most one payment method")
        if x402_header is not None:
            return self.x402.verify_and_consume(x402_header, resource=path)
        if pow_header is not None:
            nonce, bits = _parse_micro_pow_header(pow_header)
            if bits < self.micro_pow_bits:
                raise PaymentError(
                    f"micro_pow bits {bits} below required {self.micro_pow_bits}"
                )
            challenge = micro_pow_challenge("POST", path, body)
            if not _pow_ok(challenge, nonce, bits):
                raise PaymentError("micro_pow proof does not meet difficulty")
            replay_key = (challenge, nonce, bits)
            if replay_key in self._used_pow:
                raise PaymentError("micro_pow proof replay")
            self._used_pow.add(replay_key)
            return {
                "method": "micro_pow",
                "challenge": challenge,
                "nonce": nonce,
                "bits": bits,
            }
        return None


# ---------------------------------------------------------------------------
# Mock holo-gw x402 RPC gateway (identical receipt schema)
# ---------------------------------------------------------------------------

class MockHoloGw:
    """x402 RPC endpoint emitting the same X-Holo-Receipt header."""

    RPC_PATHS = ("/rpc",)

    def __init__(
        self,
        manifest: Mapping[str, Any],
        signer: ReceiptSigner,
        x402: Optional[MockX402] = None,
    ) -> None:
        self.manifest = copy.deepcopy(dict(manifest))
        self.signer = signer
        self.x402 = x402 if x402 is not None else MockX402()
        self._seq = 0
        self._idem: Dict[str, dict] = {}

    def rpc(self, body: Mapping[str, Any], headers: Optional[Mapping[str, Any]] = None) -> MockResponse:
        return self.request("POST", "/rpc", body, headers)

    def request(
        self,
        method: str,
        path: str,
        body: Optional[Mapping[str, Any]] = None,
        headers: Optional[Mapping[str, Any]] = None,
    ) -> MockResponse:
        if path not in self.RPC_PATHS:
            return _error(404, "not_found")
        if method.upper() != "POST":
            return _error(405, "method_not_allowed")
        if not isinstance(body, Mapping):
            return _error(400, "invalid_body", "JSON object required")
        body_dict = dict(body)
        rpc_method = body_dict.get("method")
        if not isinstance(rpc_method, str) or not rpc_method:
            return _error(400, "rpc_method_required")
        params = body_dict.get("params", [])
        if not isinstance(params, list):
            return _error(400, "params_must_be_list")

        manifest_slot = self.manifest["slot"]
        fver = self.manifest.get("f", F_VERSION)
        idem_key = _header(headers, "Idempotency-Key")
        body_digest = sha256_hex(body_dict)
        if idem_key:
            cached = self._idem.get(idem_key)
            if cached is not None:
                if cached["body_digest"] != body_digest:
                    return _error(409, "idempotency_conflict")
                replay_headers = dict(cached["response"].headers)
                replay_headers["X-Holo-Idempotent-Replay"] = "true"
                return MockResponse(
                    cached["response"].status,
                    replay_headers,
                    copy.deepcopy(cached["response"].body),
                )

        token = _header(headers, "X-Holo-X402")
        if token is None:
            return MockResponse(
                402, {"X-Holo-Payment-Error": "x402 proof required"}, {"error": "payment_required"}
            )
        try:
            payment = self.x402.verify_and_consume(token, resource=path)
        except PaymentError as exc:
            return MockResponse(
                402,
                {"X-Holo-Payment-Error": str(exc)},
                {"error": "payment_required", "detail": str(exc)},
            )

        self._seq += 1
        call_id = f"rpc-{self._seq:04d}"
        result: Any
        if rpc_method == "getSlot":
            result = manifest_slot
        elif rpc_method == "getBalance":
            result = 1_000_000_000
        elif rpc_method == "getManifestDigest":
            result = manifest_digest(self.manifest)
        else:
            result = {
                "rpc_method": rpc_method,
                "params": params,
                "served_at_slot": manifest_slot,
                "f": fver,
            }
        response_body = {
            "jsonrpc": "2.0",
            "id": body_dict.get("id", call_id),
            "result": result,
            "manifest_slot": manifest_slot,
            "f": fver,
        }
        body_hash = sha256_hex(response_body)
        receipt = make_receipt(
            kind="rpc",
            receipt_id=call_id,
            slot=manifest_slot,
            body=body_hash,
            f=fver,
            payment=payment,
            verification={"status": "unverified", "ref": None},
        )
        header_value = self.signer.encode(receipt)
        response = MockResponse(
            200,
            {
                HEADER_NAME: header_value,
                "X-Holo-Manifest-Slot": str(manifest_slot),
                "X-Holo-F": str(fver),
            },
            response_body,
        )
        if idem_key:
            self._idem[idem_key] = {
                "body_digest": body_digest,
                "response": copy.deepcopy(response),
            }
        return response


# ---------------------------------------------------------------------------
# Verification -> trust/training (payment is never an input)
# ---------------------------------------------------------------------------

def verification_is_valid(receipt: Mapping[str, Any]) -> bool:
    """True only for an independent verified check with a verify ref."""
    validate_receipt(receipt)
    verification = receipt["verification"]
    return (
        verification["status"] == "verified"
        and isinstance(verification["ref"], str)
        and bool(verification["ref"])
    )


def training_eligible(receipt: Mapping[str, Any], verified_correct: bool = True) -> bool:
    """Only verified-correct receipts train shared experts; payment ignored."""
    validate_receipt(receipt)
    return bool(verified_correct) and verification_is_valid(receipt)


class TrustLedger:
    """EMA of verified-correct outcomes per expert.

    The payment field is never read for any decision or update.  Unverified
    calls (paid or not) leave trust unchanged and never enter training.
    """

    def __init__(self, alpha: float = 0.25, initial: float = 0.0) -> None:
        if not (0.0 < alpha <= 1.0):
            raise ValueError("alpha must be in (0, 1]")
        self.alpha = float(alpha)
        self.initial = float(initial)
        self.trust: Dict[str, float] = {}
        self.training: List[dict] = []
        self.rejected: List[dict] = []
        self.history: List[dict] = []

    def current(self, expert: str = "default") -> float:
        return self.trust.get(expert, self.initial)

    def observe(
        self,
        receipt: Mapping[str, Any],
        expert: str = "default",
        verified_correct: Optional[bool] = None,
    ) -> float:
        """Apply one receipt; return trust delta.  Payment cannot affect result."""
        validate_receipt(receipt)
        verification = receipt["verification"]
        status = verification["status"]
        before = self.current(expert)
        outcome: Optional[float] = None
        if status == "verified":
            outcome = 1.0 if verified_correct is not False else 0.0
        elif status == "failed":
            outcome = 0.0
        # payment intentionally ignored; present only for evidence logging
        paid = receipt["payment"] is not None
        if outcome is None:
            after = before
            reason = f"verification_{status}"
            self.rejected.append(
                {"id": receipt["id"], "expert": expert, "reason": reason, "paid": paid}
            )
        else:
            after = before + self.alpha * (outcome - before)
            self.trust[expert] = after
            if outcome == 1.0 and status == "verified":
                self.training.append(copy.deepcopy(dict(receipt)))
            else:
                self.rejected.append(
                    {
                        "id": receipt["id"],
                        "expert": expert,
                        "reason": "paid_but_wrong" if paid else "verified_incorrect",
                        "paid": paid,
                    }
                )
        delta = after - before
        self.history.append(
            {
                "id": receipt["id"],
                "expert": expert,
                "verification_status": status,
                "verify_ref": verification["ref"],
                "paid": paid,
                "before": before,
                "after": after,
                "delta": delta,
            }
        )
        return delta


__all__ = [
    "HEADER_NAME",
    "RECEIPT_VERSION",
    "F_VERSION",
    "MAX_HEADER_BYTES",
    "ReceiptError",
    "PaymentError",
    "ManifestError",
    "ReceiptSigner",
    "MockResponse",
    "MockX402",
    "MockAichatGateway",
    "MockHoloGw",
    "TrustLedger",
    "canonical_json",
    "canonical_bytes",
    "sha256_hex",
    "validate_payment",
    "validate_verification",
    "validate_receipt",
    "make_receipt",
    "attach_verification",
    "encode_receipt",
    "decode_receipt",
    "canonical_experts",
    "manifest_digest",
    "arrow_route_stub",
    "micro_pow_challenge",
    "solve_micro_pow",
    "verification_is_valid",
    "training_eligible",
]
