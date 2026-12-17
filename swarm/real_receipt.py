"""Real signed three-field ``X-Holo-Receipt`` (hr1 HMAC-SHA256) codec.

This is the w20-compatible receipt codec that replaces the temporary
``holoio.v1.<ms>.<seq>.<hex>`` timestamp+random header on the two live
issuers (holo-gw and the aichat-edge-compat Worker).

Wire format (single ASCII header, no whitespace/newlines, <=1024 bytes)::

    hr1.<key_id>.<base64url(canonical-json(receipt))>.<base64url(HMAC-SHA256)>

The MAC covers ``hr1.<key_id>.<payload_b64>``.  ``canonical-json`` is
sorted-key, separator-tight UTF-8 JSON.  Decoding rejects non-canonical
payloads, unknown key ids, bad MACs (constant-time compare), malformed
fields, and unknown schema versions.

Receipt fields (SPEC section 0 three-field separation):

* ``payment``       demand signal only: ``{"method":"free"}``,
                    ``micro_pow`` (w20 shape) or ``x402`` (w20 shape).
                    Never a truth label and never router trust.
* ``verification``  independent check: ``{"status", "ref"}``.  The only
                    input to training and trust.
* ``slot``          finalized non-negative Solana slot fixing the eligible
                    manifest; ``f`` names the rule-function version.

Optional extension fields ``manifest``, ``manifest_sha256`` /
``manifest_hash``, ``seed`` and ``trace_root`` may be present for routed
calls; they are validated strictly.  Without them the receipt is exactly
the w20 eight-field schema.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import json
import re
from typing import Any, Dict, List, Mapping, Optional, Tuple, Union

HEADER_NAME = "X-Holo-Receipt"
HEADER_PREFIX = "hr1"
RECEIPT_VERSION = "holo/receipt/1"
F_VERSION = "holo-f/1"
MAX_HEADER_BYTES = 1024

KINDS = ("inference", "rpc")
PAYMENT_METHODS = ("free", "micro_pow", "x402")
VERIFY_STATUSES = ("unverified", "pending", "verified", "failed")
OPTIONAL_FIELDS = ("manifest", "manifest_sha256", "manifest_hash", "seed", "trace_root")

_F_RE = re.compile(r"^holo-f/[0-9]+$")
_KEY_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_B64U_RE = re.compile(r"^[A-Za-z0-9_-]*$")
_TEMP_HEADER_RE = re.compile(r"^holoio\.v1(?:\.[0-9a-fA-F]+)+$")


class ReceiptError(ValueError):
    """Raised when a receipt or header fails schema/codec/MAC validation."""


class ReplayError(ReceiptError):
    """Raised when replaying a receipt against response bytes fails."""


# ---------------------------------------------------------------------------
# Canonical encoding + hashing (identical to w20 gateway_receipt)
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
    elif isinstance(data, bytearray):
        raw = bytes(data)
    elif isinstance(data, str):
        raw = data.encode("utf-8")
    else:
        raw = canonical_bytes(data)
    return hashlib.sha256(raw).hexdigest()


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def looks_like_temp_header(value: Any) -> bool:
    """True for the old timestamp+random stub header (NOT a receipt)."""
    return isinstance(value, str) and bool(_TEMP_HEADER_RE.match(value.strip()))


# ---------------------------------------------------------------------------
# Receipt schema validation (w20 strict + optional routed-call fields)
# ---------------------------------------------------------------------------

def validate_payment(payment: Any) -> Optional[dict]:
    """Validate optional demand-signal payment.  Never used for trust."""
    if payment is None:
        return None
    if not isinstance(payment, dict):
        raise ReceiptError("payment must be null or an object")
    method = payment.get("method")
    if method not in PAYMENT_METHODS:
        raise ReceiptError(f"unknown payment method: {method!r}")

    if method == "free":
        if set(payment) != {"method"}:
            raise ReceiptError("free payment fields mismatch")
        return payment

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

    # x402 (w20 shape): method/tx/payer/amount/resource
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


def _validate_optional(field: str, value: Any) -> None:
    if field == "manifest":
        if isinstance(value, str):
            if not value or len(value) > 256:
                raise ReceiptError("manifest must be a non-empty string <=256 chars")
        elif isinstance(value, dict):
            try:
                raw = canonical_bytes(value)
            except (TypeError, ValueError) as exc:
                raise ReceiptError("manifest must be JSON-serializable") from exc
            if len(raw) > 512:
                raise ReceiptError("manifest object must be <=512 canonical bytes")
        else:
            raise ReceiptError("manifest must be a string or object")
    elif field in ("manifest_sha256", "manifest_hash", "trace_root"):
        if not isinstance(value, str) or not _HEX64_RE.match(value):
            raise ReceiptError(f"{field} must be a 64-char lowercase sha256 hex digest")
    elif field == "seed":
        if isinstance(value, str):
            if not value or len(value) > 128:
                raise ReceiptError("seed must be a non-empty string <=128 chars")
        elif _is_int(value):
            if value < 0:
                raise ReceiptError("seed int must be non-negative")
        else:
            raise ReceiptError("seed must be a string or non-negative int")


def validate_receipt(receipt: Any, strict_w20: bool = False) -> dict:
    """Strict single-schema validation for inference and RPC receipts.

    ``strict_w20=True`` rejects the optional routed-call fields and enforces
    exactly the eight w20 fields.  Default accepts only the documented
    optional fields in addition to the required eight.
    """
    if not isinstance(receipt, dict):
        raise ReceiptError("receipt must be an object")
    required = {"v", "kind", "id", "slot", "f", "body", "payment", "verification"}
    keys = set(receipt)
    missing = sorted(required - keys)
    extra = sorted(keys - required)
    if missing:
        raise ReceiptError(f"receipt fields mismatch; missing={missing} extra={extra}")
    if extra and (strict_w20 or any(k not in OPTIONAL_FIELDS for k in extra)):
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
    for field in extra:
        _validate_optional(field, receipt[field])
    return receipt


def make_receipt(
    kind: str,
    receipt_id: str,
    slot: int,
    body: str,
    f: str = F_VERSION,
    payment: Any = None,
    verification: Any = None,
    **optional: Any,
) -> dict:
    """Build and validate a receipt from a hex body commitment."""
    if verification is None:
        verification = {"status": "unverified", "ref": None}
    receipt: Dict[str, Any] = {
        "v": RECEIPT_VERSION,
        "kind": kind,
        "id": receipt_id,
        "slot": slot,
        "f": f,
        "body": body,
        "payment": payment,
        "verification": verification,
    }
    for key, value in optional.items():
        if key not in OPTIONAL_FIELDS:
            raise ReceiptError(f"unknown optional receipt field: {key!r}")
        receipt[key] = value
    return validate_receipt(receipt)


def make_receipt_for_bytes(
    kind: str,
    receipt_id: str,
    slot: int,
    response_bytes: Union[bytes, bytearray, str],
    f: str = F_VERSION,
    payment: Any = None,
    verification: Any = None,
    **optional: Any,
) -> dict:
    """Build a receipt whose ``body`` is sha256 of the exact response bytes."""
    if isinstance(response_bytes, str):
        response_bytes = response_bytes.encode("utf-8")
    body = hashlib.sha256(bytes(response_bytes)).hexdigest()
    return make_receipt(
        kind=kind,
        receipt_id=receipt_id,
        slot=slot,
        body=body,
        f=f,
        payment=payment,
        verification=verification,
        **optional,
    )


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


def _split_header(header_value: Any) -> Tuple[str, str, str, str]:
    if not isinstance(header_value, str):
        raise ReceiptError("header value must be a string")
    if looks_like_temp_header(header_value):
        raise ReceiptError(
            "temporary timestamp+random header is NOT a receipt; expected hr1.<key_id>.<payload>.<mac>"
        )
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
    if not isinstance(kid, str) or not _KEY_ID_RE.match(kid):
        raise ReceiptError(f"invalid receipt key id: {kid!r}")
    if not mac_b64:
        raise ReceiptError("receipt header missing MAC")
    return prefix, kid, payload_b64, mac_b64


def parse_header(header_value: str) -> dict:
    """Structurally parse an hr1 header (no MAC check) into a validated receipt."""
    prefix, kid, payload_b64, mac_b64 = _split_header(header_value)
    payload = _b64u_decode(payload_b64)
    _b64u_decode(mac_b64)
    try:
        receipt = json.loads(payload.decode("utf-8"))
    except Exception as exc:
        raise ReceiptError("receipt payload is not UTF-8 JSON") from exc
    if canonical_bytes(receipt) != payload:
        raise ReceiptError("receipt payload is not canonically encoded")
    return validate_receipt(receipt)


def inspect_header(header_value: str) -> dict:
    """Inspect an hr1 header without a signing key (structural checks only)."""
    prefix, kid, payload_b64, mac_b64 = _split_header(header_value)
    payload = _b64u_decode(payload_b64)
    mac = _b64u_decode(mac_b64)
    try:
        receipt = json.loads(payload.decode("utf-8"))
    except Exception as exc:
        raise ReceiptError("receipt payload is not UTF-8 JSON") from exc
    canonical = canonical_bytes(receipt)
    if canonical != payload:
        raise ReceiptError("receipt payload is not canonically encoded")
    validate_receipt(receipt)
    return {
        "key_id": kid,
        "payload_b64": payload_b64,
        "mac_b64": mac_b64,
        "mac_len": len(mac),
        "header_bytes": len(header_value.encode("ascii")),
        "canonical": True,
        "receipt": receipt,
    }


def verify_header_mac(header_value: str, key: Any, key_id: Optional[str] = None) -> Tuple[bool, str, Optional[str]]:
    """Verify only the HMAC of an hr1 header.  Returns (ok, kid, error)."""
    try:
        prefix, kid, payload_b64, mac_b64 = _split_header(header_value)
    except ReceiptError as exc:
        return False, "", str(exc)
    if key_id is not None and kid != key_id:
        return False, kid, f"unknown receipt key id: {kid!r}"
    if isinstance(key, str):
        key = key.encode("utf-8")
    if not isinstance(key, (bytes, bytearray)) or len(key) < 8:
        return False, kid, "signing key must be at least 8 bytes"
    try:
        got_mac = _b64u_decode(mac_b64)
    except ReceiptError as exc:
        return False, kid, str(exc)
    signing_input = f"{prefix}.{kid}.{payload_b64}"
    expected = hmac.new(bytes(key), signing_input.encode("ascii"), hashlib.sha256).digest()
    if not hmac.compare_digest(got_mac, expected):
        return False, kid, "receipt MAC verification failed"
    return True, kid, None


class ReceiptSigner:
    """HMAC-SHA256 signer/verifier for X-Holo-Receipt values."""

    def __init__(self, key: Any, key_id: str = "holo-gw"):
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
        prefix, kid, payload_b64, mac_b64 = _split_header(header_value)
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


def encode_receipt(receipt: Mapping[str, Any], key: Any, key_id: str = "holo-gw") -> str:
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
        if not _KEY_ID_RE.match(key_id):
            raise ReceiptError(f"invalid receipt key id: {key_id!r}")
    return ReceiptSigner(keys, key_id).decode(header_value)


# ---------------------------------------------------------------------------
# Replay: recompute body hash from response bytes and check fields/slot/f/MAC
# ---------------------------------------------------------------------------

def replay_check(
    header_value: str,
    keys: Any,
    response_bytes: Union[bytes, bytearray, str],
    *,
    expected_kind: Optional[str] = None,
    expected_slot: Optional[int] = None,
    min_slot: int = 0,
    max_slot: Optional[int] = None,
    expected_f: Optional[str] = None,
    key_id: Optional[str] = None,
) -> dict:
    """Replay-verify a receipt against the exact response bytes.

    Returns a structured result with ``ok`` and per-check booleans.  Never
    raises for receipt/replay failures so probes can record the reason.
    """
    checks: Dict[str, bool] = {
        "header_decodes": False,
        "mac_valid": False,
        "body_hash_matches": False,
        "kind_ok": False,
        "slot_ok": False,
        "f_ok": False,
    }
    result: Dict[str, Any] = {
        "ok": False,
        "checks": checks,
        "error": None,
        "receipt": None,
        "recomputed_body": None,
    }
    if isinstance(response_bytes, str):
        response_bytes = response_bytes.encode("utf-8")
    raw = bytes(response_bytes)
    recomputed = hashlib.sha256(raw).hexdigest()
    result["recomputed_body"] = recomputed
    try:
        receipt = decode_receipt(header_value, keys, key_id=key_id)
    except ReceiptError as exc:
        result["error"] = str(exc)
        return result
    checks["header_decodes"] = True
    checks["mac_valid"] = True
    result["receipt"] = receipt
    checks["body_hash_matches"] = receipt["body"] == recomputed
    checks["kind_ok"] = expected_kind is None or receipt["kind"] == expected_kind
    slot = receipt["slot"]
    slot_ok = _is_int(slot) and slot >= 0
    if min_slot is not None:
        slot_ok = slot_ok and slot >= max(0, int(min_slot))
    if expected_slot is not None:
        slot_ok = slot_ok and slot == expected_slot
    if max_slot is not None:
        slot_ok = slot_ok and slot <= max_slot
    checks["slot_ok"] = bool(slot_ok)
    checks["f_ok"] = expected_f is None or receipt["f"] == expected_f
    result["ok"] = all(checks.values())
    if not result["ok"]:
        failed = [name for name, passed in checks.items() if not passed]
        result["error"] = "replay check failed: " + ",".join(failed)
    return result


def replay_receipt(
    header_value: str,
    keys: Any,
    response_bytes: Union[bytes, bytearray, str],
    **kwargs: Any,
) -> dict:
    """Replay-verify and raise ReplayError on any mismatch."""
    result = replay_check(header_value, keys, response_bytes, **kwargs)
    if not result["ok"]:
        raise ReplayError(result["error"] or "replay failed")
    return result["receipt"]  # type: ignore[return-value]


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
    """EMA of verified-correct outcomes per expert.  Payment is never read."""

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
        validate_receipt(receipt)
        verification = receipt["verification"]
        status = verification["status"]
        before = self.current(expert)
        outcome: Optional[float] = None
        if status == "verified":
            outcome = 1.0 if verified_correct is not False else 0.0
        elif status == "failed":
            outcome = 0.0
        paid = receipt["payment"] not in (None, {"method": "free"})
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


# ---------------------------------------------------------------------------
# Mock real issuer used by sim/tests (exact response bytes -> real hr1 header)
# ---------------------------------------------------------------------------

class IssuedResponse:
    def __init__(self, status: int, headers: Mapping[str, str], body: bytes, receipt: Optional[dict] = None):
        self.status = int(status)
        self.headers = dict(headers)
        self.body = bytes(body)
        self.receipt = receipt

    @property
    def header_value(self) -> Optional[str]:
        for key, value in self.headers.items():
            if key.lower() == HEADER_NAME.lower():
                return value
        return None

    @property
    def body_sha256(self) -> str:
        return hashlib.sha256(self.body).hexdigest()


class MockRealIssuer:
    """Minimal real-format issuer: signs sha256 of the exact response bytes."""

    def __init__(self, signer: ReceiptSigner, slot_provider: Any, kind: str = "inference"):
        if kind not in KINDS:
            raise ReceiptError(f"bad kind: {kind!r}")
        self.signer = signer
        self.slot_provider = slot_provider
        self.kind = kind
        self._seq = 0

    def _slot(self) -> int:
        slot = self.slot_provider() if callable(self.slot_provider) else self.slot_provider
        if not _is_int(slot) or slot < 0:
            raise ReceiptError("finalized slot provider returned invalid slot")
        return slot

    def emit(
        self,
        response_bytes: Union[bytes, str],
        *,
        status: int = 200,
        kind: Optional[str] = None,
        receipt_id: Optional[str] = None,
        slot: Optional[int] = None,
        f: str = F_VERSION,
        payment: Any = None,
        verification: Any = None,
        **optional: Any,
    ) -> IssuedResponse:
        raw = response_bytes.encode("utf-8") if isinstance(response_bytes, str) else bytes(response_bytes)
        if slot is None:
            slot = self._slot()
        self._seq += 1
        rid = receipt_id or hashlib.sha256(
            f"{self.kind}:{self._seq}:{slot}:{hashlib.sha256(raw).hexdigest()}".encode("ascii")
        ).hexdigest()
        receipt = make_receipt_for_bytes(
            kind=kind or self.kind,
            receipt_id=rid,
            slot=slot,
            response_bytes=raw,
            f=f,
            payment=payment,
            verification=verification,
            **optional,
        )
        header = self.signer.encode(receipt)
        return IssuedResponse(
            status,
            {"content-type": "application/json", HEADER_NAME: header},
            raw,
            receipt,
        )

    # -- mock endpoints ----------------------------------------------------
    def models(self, payload: Mapping[str, Any], **kwargs: Any) -> IssuedResponse:
        import json as _json
        raw = _json.dumps({"object": "list", "data": [], **dict(payload)}, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return self.emit(raw, kind="inference", **kwargs)

    def rpc(self, result: Any, rpc_id: Any = 1, **kwargs: Any) -> IssuedResponse:
        import json as _json
        raw = _json.dumps(
            {"jsonrpc": "2.0", "id": rpc_id, "result": result},
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return self.emit(raw, kind="rpc", **kwargs)


__all__ = [
    "HEADER_NAME",
    "HEADER_PREFIX",
    "RECEIPT_VERSION",
    "F_VERSION",
    "MAX_HEADER_BYTES",
    "KINDS",
    "PAYMENT_METHODS",
    "VERIFY_STATUSES",
    "OPTIONAL_FIELDS",
    "ReceiptError",
    "ReplayError",
    "ReceiptSigner",
    "IssuedResponse",
    "MockRealIssuer",
    "TrustLedger",
    "canonical_json",
    "canonical_bytes",
    "sha256_hex",
    "looks_like_temp_header",
    "validate_payment",
    "validate_verification",
    "validate_receipt",
    "make_receipt",
    "make_receipt_for_bytes",
    "attach_verification",
    "parse_header",
    "inspect_header",
    "verify_header_mac",
    "encode_receipt",
    "decode_receipt",
    "replay_check",
    "replay_receipt",
    "verification_is_valid",
    "training_eligible",
]
