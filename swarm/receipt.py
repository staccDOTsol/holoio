"""HoloIO Swarm receipts, trust ledger, spot checks, permission gating and anti-collapse.

Implements SPEC.md sections 0, 6 and 8:

§0  Every call yields one receipt with three separate fields:
      - payment      : what someone wanted (demand signal ONLY)
      - verification : independent check result (schema_checker | reference_replay |
                       exact_circuit); the ONLY thing that feeds training and trust
      - slot         : finalized Solana slot fixing the eligible expert manifest
    Prompts/transcripts stay off-chain and out of shared training by default.
    Only public or explicitly opted-in, verified examples train shared experts.
    Untrusted text is fenced before it is rendered into training material.

§6  Trust = EMA of verified-correct outcomes only (never dollars).
    No verified calls for N epochs -> weight decays to 0 (entry is NOT deleted).
    Spot checks are sampled deterministically from a slot/block hash seed and
    replayed on a reference implementation; deterministic mismatches mark the
    expert slashable (stake slash evidence, trust zeroed).

§8  Anti-collapse: train on outside evidence only, and track per-pool lexical
    diversity against a held-out external set.  Market traffic is not counted as
    outside evidence and cannot by itself keep a pool healthy.

Design notes / honest boundaries
--------------------------------
* Canonical JSON is UTF-8, sorted keys, compact separators, no NaN; amounts are
  integer atomic units (lamports), never floats.
* ``Receipt.receipt_id`` hashes the full canonical payload INCLUDING payment
  (the receipt is the immutable call artifact).  Everything on the trust /
  training / spot-check path uses ``VerifiedRecord.record_id`` which hashes
  only ``verification`` + ``slot``.  Those code paths never read ``.payment``
  at all (proven in tests with a raising proxy object).
* Trust decay is linear in the effective weight: ``effective = ema * max(0,
  1 - elapsed/N)``, exactly 0 at ``elapsed >= N``.  The EMA base is retained so
  a new verified call after a quiet period restarts from the decayed effective
  value, not from the old peak.
* Diversity is a deterministic lexical n-gram entropy/novelty proxy measured
  against held-out external texts.  It is NOT an embedding-based semantic
  metric; it catches repetition collapse and closed-loop/self-generated
  training, not subtle semantic drift.
* Spot-check selection ranks records by SHA-256 of
  ``(slot, block_hash, salt, payment-blind record_id)`` — no RNG version
  dependence and payment-blind.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Optional, Sequence

from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

# ---------------------------------------------------------------------------
# Schema constants
# ---------------------------------------------------------------------------

SCHEMA_VERSION = "holoio.swarm.receipt.v1"
TRUST_SCHEMA_VERSION = "holoio.swarm.trust.v1"
DIVERSITY_SCHEMA_VERSION = "holoio.swarm.diversity.v1"
FENCE_VERSION = "holoio.v1"

VERIFICATION_KINDS = ("schema_checker", "reference_replay", "exact_circuit")
PAYMENT_OUTCOMES = ("settled", "failed", "pending", "refunded", "free")
PERMISSIONS = ("public", "opt_in", "private")

#: Sources that count as outside evidence for §8.  Paid market traffic and the
#: model's own generated data are deliberately excluded.
OUTSIDE_EVIDENCE_SOURCES = ("public_dataset", "external_capture", "opt_in_capture")
ALL_SOURCES = OUTSIDE_EVIDENCE_SOURCES + ("market_event", "self_generated")

SOLANA_SLOTS_PER_EPOCH = 432_000  # frozen in trust schema v1

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class ReceiptError(ValueError):
    """Base class for receipt / swarm ledger validation errors."""


class SchemaError(ReceiptError):
    """Payload does not match the frozen schema."""


class IntegrityError(ReceiptError):
    """Receipt content does not match its receipt_id."""


# ---------------------------------------------------------------------------
# Canonical JSON + hashing
# ---------------------------------------------------------------------------


def canonical_json(obj: Any) -> str:
    """Deterministic canonical JSON: UTF-8, sorted keys, compact, no NaN."""
    return json.dumps(
        obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def canonical_bytes(obj: Any) -> bytes:
    return canonical_json(obj).encode("utf-8")


def sha256_hex(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def sha256_json(obj: Any) -> str:
    return sha256_hex(canonical_bytes(obj))


def output_digest(output: Any) -> str:
    """Digest used for verification.output_sha256 and reference replay.

    str -> sha256(utf-8 bytes); bytes -> sha256(bytes); anything else ->
    sha256(canonical JSON).  This is the only accepted notion of "the output".
    """
    if isinstance(output, bytes):
        return hashlib.sha256(output).hexdigest()
    if isinstance(output, str):
        return hashlib.sha256(output.encode("utf-8")).hexdigest()
    return sha256_json(output)


# ---------------------------------------------------------------------------
# Field validation helpers
# ---------------------------------------------------------------------------


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _require_hex64(value: Any, where: str) -> None:
    if not isinstance(value, str) or not _HEX64_RE.match(value):
        raise SchemaError(f"{where}: expected 64 lowercase hex chars, got {value!r}")


def _require_block_hash(value: Any, where: str = "block_hash") -> None:
    # Solana finalized block hashes are base58 strings; tests may use hex.
    if not isinstance(value, str) or not (16 <= len(value) <= 128):
        raise SchemaError(f"{where}: expected non-empty hash string (16..128 chars)")
    if any(ch.isspace() for ch in value):
        raise SchemaError(f"{where}: must not contain whitespace")


def _check_keys(
    obj: Any,
    required: Sequence[str],
    optional: Sequence[str] = (),
    where: str = "object",
) -> None:
    if not isinstance(obj, dict):
        raise SchemaError(f"{where}: expected JSON object/dict")
    allowed = set(required) | set(optional)
    unknown = set(obj.keys()) - allowed
    if unknown:
        raise SchemaError(f"{where}: unknown field(s) {sorted(unknown)}")
    missing = set(required) - set(obj.keys())
    if missing:
        raise SchemaError(f"{where}: missing field(s) {sorted(missing)}")


# Keys that must never appear in a receipt's verification evidence: prompts and
# transcripts stay off-chain.  Evidence is limited to small scalar metadata.
_FORBIDDEN_EVIDENCE_KEY_FRAGMENTS = (
    "prompt",
    "completion",
    "transcript",
    "message",
    "content",
    "raw_text",
    "raw_output",
    "conversation",
)
_MAX_EVIDENCE_STRING = 160
_MAX_EVIDENCE_BYTES = 1024


def _validate_no_transcript(
    value: Any, where: str = "evidence", depth: int = 0
) -> None:
    if depth > 6:
        raise SchemaError(f"{where}: evidence nesting too deep (max 6)")
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str) or not key or len(key) > 64:
                raise SchemaError(f"{where}: invalid key {key!r}")
            lowered = key.lower()
            for fragment in _FORBIDDEN_EVIDENCE_KEY_FRAGMENTS:
                if fragment in lowered:
                    raise SchemaError(
                        f"{where}: transcript-like field {key!r} forbidden; "
                        "prompts/transcripts stay off-chain"
                    )
            _validate_no_transcript(item, f"{where}.{key}", depth + 1)
    elif isinstance(value, (list, tuple)):
        if len(value) > 32:
            raise SchemaError(f"{where}: array too long for evidence (max 32)")
        for index, item in enumerate(value):
            _validate_no_transcript(item, f"{where}[{index}]", depth + 1)
    elif isinstance(value, str):
        if len(value) > _MAX_EVIDENCE_STRING:
            raise SchemaError(
                f"{where}: string value longer than {_MAX_EVIDENCE_STRING} chars; "
                "transcripts/raw text stay off-chain"
            )
    elif isinstance(value, (bool, int, float)) or value is None:
        if isinstance(value, float) and not math.isfinite(value):
            raise SchemaError(f"{where}: non-finite float")
    else:
        raise SchemaError(f"{where}: unsupported evidence type {type(value).__name__}")


# ---------------------------------------------------------------------------
# Three-field receipt schema
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Payment:
    """Demand signal ONLY.

    What someone wanted and what they paid.  Never a truth label, never router
    trust, never training eligibility.  Do not read these fields from training
    selection or TrustLedger code; the tests enforce that with a raising proxy.
    """

    payer: str
    amount: int  # atomic units (e.g. lamports); integer, never float
    asset: str = "lamports"
    outcome: str = "settled"  # demand signal: settled|failed|pending|refunded|free
    tx_sig: Optional[str] = None
    payment_id: Optional[str] = None

    def __post_init__(self) -> None:
        if not isinstance(self.payer, str) or not self.payer.strip() or len(self.payer) > 128:
            raise SchemaError("payment.payer: expected non-empty string (<=128 chars)")
        if not _is_int(self.amount) or self.amount < 0:
            raise SchemaError("payment.amount: expected non-negative integer atomic units")
        if not isinstance(self.asset, str) or not self.asset.strip() or len(self.asset) > 64:
            raise SchemaError("payment.asset: expected non-empty string (<=64 chars)")
        if self.outcome not in PAYMENT_OUTCOMES:
            raise SchemaError(
                f"payment.outcome: expected one of {PAYMENT_OUTCOMES}, got {self.outcome!r}"
            )
        for name in ("tx_sig", "payment_id"):
            value = getattr(self, name)
            if value is not None and (
                not isinstance(value, str) or len(value) > 160 or not value
            ):
                raise SchemaError(f"payment.{name}: expected non-empty string (<=160) or None")

    def to_dict(self) -> dict:
        out: dict[str, Any] = {
            "payer": self.payer,
            "amount": self.amount,
            "asset": self.asset,
            "outcome": self.outcome,
        }
        if self.tx_sig is not None:
            out["tx_sig"] = self.tx_sig
        if self.payment_id is not None:
            out["payment_id"] = self.payment_id
        return out

    @classmethod
    def from_dict(cls, data: Any) -> "Payment":
        _check_keys(
            data,
            required=("payer", "amount", "asset", "outcome"),
            optional=("tx_sig", "payment_id"),
            where="payment",
        )
        return cls(
            payer=data["payer"],
            amount=data["amount"],
            asset=data["asset"],
            outcome=data["outcome"],
            tx_sig=data.get("tx_sig"),
            payment_id=data.get("payment_id"),
        )


@dataclass(frozen=True)
class Verification:
    """Independent check of the result — the only input to training and trust."""

    kind: str  # schema_checker | reference_replay | exact_circuit
    passed: bool
    example_id: str  # pointer into the off-chain example store
    output_sha256: str  # digest of the checked output (never the output itself)
    verifier: str  # reference node / circuit id / checker id
    checker_version: str = "v1"
    evidence: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.kind not in VERIFICATION_KINDS:
            raise SchemaError(
                f"verification.kind: expected one of {VERIFICATION_KINDS}, got {self.kind!r}"
            )
        if not isinstance(self.passed, bool):
            raise SchemaError("verification.passed: expected bool")
        if not isinstance(self.example_id, str) or not self.example_id.strip() or len(self.example_id) > 128:
            raise SchemaError("verification.example_id: expected non-empty string (<=128)")
        _require_hex64(self.output_sha256, "verification.output_sha256")
        if not isinstance(self.verifier, str) or not self.verifier.strip() or len(self.verifier) > 128:
            raise SchemaError("verification.verifier: expected non-empty string (<=128)")
        if not isinstance(self.checker_version, str) or not self.checker_version or len(self.checker_version) > 32:
            raise SchemaError("verification.checker_version: expected non-empty string (<=32)")
        if not isinstance(self.evidence, Mapping):
            raise SchemaError("verification.evidence: expected object/dict")
        evidence = dict(self.evidence)
        _validate_no_transcript(evidence)
        if len(canonical_bytes(evidence)) > _MAX_EVIDENCE_BYTES:
            raise SchemaError(
                f"verification.evidence: canonical size exceeds {_MAX_EVIDENCE_BYTES} bytes"
            )
        object.__setattr__(self, "evidence", evidence)

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "passed": self.passed,
            "example_id": self.example_id,
            "output_sha256": self.output_sha256,
            "verifier": self.verifier,
            "checker_version": self.checker_version,
            "evidence": dict(self.evidence),
        }

    @classmethod
    def from_dict(cls, data: Any) -> "Verification":
        _check_keys(
            data,
            required=(
                "kind",
                "passed",
                "example_id",
                "output_sha256",
                "verifier",
                "checker_version",
                "evidence",
            ),
            where="verification",
        )
        return cls(
            kind=data["kind"],
            passed=data["passed"],
            example_id=data["example_id"],
            output_sha256=data["output_sha256"],
            verifier=data["verifier"],
            checker_version=data["checker_version"],
            evidence=data["evidence"],
        )


@dataclass(frozen=True)
class SlotRef:
    """Finalized Solana slot fixing which expert manifest was eligible."""

    slot: int
    block_hash: str
    manifest_hash: str
    expert_id: str
    commitment: str = "finalized"

    def __post_init__(self) -> None:
        if not _is_int(self.slot) or self.slot < 0:
            raise SchemaError("slot.slot: expected non-negative integer finalized slot")
        _require_block_hash(self.block_hash, "slot.block_hash")
        _require_hex64(self.manifest_hash, "slot.manifest_hash")
        if not isinstance(self.expert_id, str) or not self.expert_id.strip() or len(self.expert_id) > 128:
            raise SchemaError("slot.expert_id: expected non-empty string (<=128)")
        if self.commitment != "finalized":
            raise SchemaError(
                f"slot.commitment: only 'finalized' slots are accepted, got {self.commitment!r}"
            )

    def to_dict(self) -> dict:
        return {
            "slot": self.slot,
            "block_hash": self.block_hash,
            "manifest_hash": self.manifest_hash,
            "expert_id": self.expert_id,
            "commitment": self.commitment,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "SlotRef":
        _check_keys(
            data,
            required=("slot", "block_hash", "manifest_hash", "expert_id", "commitment"),
            where="slot",
        )
        return cls(
            slot=data["slot"],
            block_hash=data["block_hash"],
            manifest_hash=data["manifest_hash"],
            expert_id=data["expert_id"],
            commitment=data["commitment"],
        )


@dataclass(frozen=True)
class VerifiedRecord:
    """Payment-blind view of a receipt: verification + slot only.

    This is the object that TrustLedger, training selection and spot checks
    consume.  ``record_id`` hashes only verification+slot, so trust state and
    training order cannot depend on payment amount, payer, or payment outcome.
    """

    verification: Verification
    slot: SlotRef

    def __post_init__(self) -> None:
        if not isinstance(self.verification, Verification):
            raise SchemaError("VerifiedRecord.verification: expected Verification")
        if not isinstance(self.slot, SlotRef):
            raise SchemaError("VerifiedRecord.slot: expected SlotRef")

    @property
    def record_id(self) -> str:
        return sha256_json(
            {
                "verification": self.verification.to_dict(),
                "slot": self.slot.to_dict(),
            }
        )

    def to_dict(self) -> dict:
        return {
            "verification": self.verification.to_dict(),
            "slot": self.slot.to_dict(),
        }


@dataclass(frozen=True)
class Receipt:
    """One call -> one receipt with exactly three separate fields."""

    payment: Payment
    verification: Verification
    slot: SlotRef
    schema: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema != SCHEMA_VERSION:
            raise SchemaError(
                f"receipt.schema: expected {SCHEMA_VERSION!r}, got {self.schema!r}"
            )
        if not isinstance(self.payment, Payment):
            raise SchemaError("receipt.payment: expected Payment")
        if not isinstance(self.verification, Verification):
            raise SchemaError("receipt.verification: expected Verification")
        if not isinstance(self.slot, SlotRef):
            raise SchemaError("receipt.slot: expected SlotRef")

    def payload(self) -> dict:
        """Canonical payload without receipt_id (schema + three fields)."""
        return {
            "schema": self.schema,
            "payment": self.payment.to_dict(),
            "verification": self.verification.to_dict(),
            "slot": self.slot.to_dict(),
        }

    @property
    def receipt_id(self) -> str:
        return sha256_json(self.payload())

    def to_dict(self) -> dict:
        out = self.payload()
        out["receipt_id"] = self.receipt_id
        return out

    def to_json(self) -> str:
        return canonical_json(self.to_dict())

    def verified_record(self) -> VerifiedRecord:
        """Return the payment-blind view.  Does not read ``self.payment``."""
        return VerifiedRecord(self.verification, self.slot)

    @classmethod
    def from_dict(cls, data: Any, verify: bool = True) -> "Receipt":
        _check_keys(
            data,
            required=("schema", "payment", "verification", "slot"),
            optional=("receipt_id",),
            where="receipt",
        )
        schema = data["schema"]
        if schema != SCHEMA_VERSION:
            raise SchemaError(
                f"receipt.schema: expected {SCHEMA_VERSION!r}, got {schema!r}"
            )
        receipt = cls(
            payment=Payment.from_dict(data["payment"]),
            verification=Verification.from_dict(data["verification"]),
            slot=SlotRef.from_dict(data["slot"]),
            schema=schema,
        )
        computed = receipt.receipt_id
        if verify:
            supplied = data.get("receipt_id")
            if supplied is None:
                raise IntegrityError("receipt_id missing; cannot verify receipt integrity")
            if supplied != computed:
                raise IntegrityError(
                    f"receipt_id mismatch: supplied {supplied!r} != computed {computed!r}"
                )
        return receipt

    @classmethod
    def from_json(cls, text: str, verify: bool = True) -> "Receipt":
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise SchemaError(f"receipt JSON invalid: {exc}") from exc
        return cls.from_dict(data, verify=verify)


def as_verified_record(obj: Any) -> VerifiedRecord:
    """Normalize a Receipt / VerifiedRecord / payment-blind proxy.

    Only accesses ``.verification`` and ``.slot``.  Never touches ``.payment``.
    """
    if isinstance(obj, VerifiedRecord):
        return obj
    if isinstance(obj, Receipt):
        return VerifiedRecord(obj.verification, obj.slot)
    if hasattr(obj, "verification") and hasattr(obj, "slot"):
        verification = obj.verification
        slot = obj.slot
        if not isinstance(verification, Verification) or not isinstance(slot, SlotRef):
            raise TypeError(
                "payment-blind view must expose Verification and SlotRef objects"
            )
        return VerifiedRecord(verification, slot)
    raise TypeError(
        f"expected Receipt, VerifiedRecord or payment-blind view, got {type(obj).__name__}"
    )


# ---------------------------------------------------------------------------
# Off-chain examples, permission gating and opt-in signatures
# ---------------------------------------------------------------------------


def opt_in_message(example_id: str, prompt: str, completion: str) -> bytes:
    body = hashlib.sha256(
        prompt.encode("utf-8") + b"\x00" + completion.encode("utf-8")
    ).hexdigest()
    return f"holoio.optin.v1:{example_id}:{body}".encode("utf-8")


def sign_opt_in(
    private_key: Ed25519PrivateKey,
    example_id: str,
    prompt: str,
    completion: str,
) -> tuple[str, str]:
    """Return (pubkey_hex, signature_hex) for an explicit opt-in."""
    message = opt_in_message(example_id, prompt, completion)
    signature = private_key.sign(message).hex()
    pubkey = private_key.public_key().public_bytes(
        Encoding.Raw, PublicFormat.Raw
    ).hex()
    return pubkey, signature


@dataclass(frozen=True)
class Example:
    """Off-chain example (prompt/transcript).  NEVER serialized into a receipt."""

    example_id: str
    prompt: str
    completion: str
    permission: str = "private"  # public | opt_in | private
    source: str = "market_event"  # see ALL_SOURCES
    opt_in_pubkey: Optional[str] = None
    opt_in_sig: Optional[str] = None

    def __post_init__(self) -> None:
        if not isinstance(self.example_id, str) or not self.example_id.strip() or len(self.example_id) > 128:
            raise SchemaError("example.example_id: expected non-empty string (<=128)")
        if not isinstance(self.prompt, str):
            raise SchemaError("example.prompt: expected str")
        if not isinstance(self.completion, str):
            raise SchemaError("example.completion: expected str")
        if self.permission not in PERMISSIONS:
            raise SchemaError(
                f"example.permission: expected one of {PERMISSIONS}, got {self.permission!r}"
            )
        if self.source not in ALL_SOURCES:
            raise SchemaError(
                f"example.source: expected one of {ALL_SOURCES}, got {self.source!r}"
            )
        for name in ("opt_in_pubkey", "opt_in_sig"):
            value = getattr(self, name)
            if value is not None and not isinstance(value, str):
                raise SchemaError(f"example.{name}: expected hex string or None")


class OffChainStore:
    """In-memory off-chain example store (prompt/completion never in receipts)."""

    def __init__(self, examples: Iterable[Example] = ()) -> None:
        self._examples: dict[str, Example] = {}
        for example in examples:
            self.add(example)

    def add(self, example: Example) -> None:
        if not isinstance(example, Example):
            raise TypeError("OffChainStore.add expects an Example")
        existing = self._examples.get(example.example_id)
        if existing is not None and existing != example:
            raise ReceiptError(
                f"conflicting duplicate example_id {example.example_id!r}"
            )
        self._examples[example.example_id] = example

    def get(self, example_id: str) -> Optional[Example]:
        return self._examples.get(example_id)

    def __contains__(self, example_id: object) -> bool:
        return example_id in self._examples

    def __len__(self) -> int:
        return len(self._examples)

    def ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._examples))

    def export_transcript(self, example_id: str) -> dict:
        """Explicit off-chain export; never called by receipt code."""
        example = self._examples[example_id]
        return {"prompt": example.prompt, "completion": example.completion}


def verify_opt_in(example: Example) -> bool:
    """Verify the Ed25519 opt-in signature binding example_id + content."""
    if example.permission != "opt_in":
        return False
    if not example.opt_in_pubkey or not example.opt_in_sig:
        return False
    try:
        pubkey = bytes.fromhex(example.opt_in_pubkey)
        signature = bytes.fromhex(example.opt_in_sig)
        if len(pubkey) != 32 or len(signature) != 64:
            return False
        key = Ed25519PublicKey.from_public_bytes(pubkey)
        key.verify(
            signature,
            opt_in_message(example.example_id, example.prompt, example.completion),
        )
        return True
    except Exception:
        return False


def check_permission(example: Example) -> tuple[bool, str]:
    """Return (eligible, reason) for shared-training permission."""
    if example.permission == "public":
        return True, "ok"
    if example.permission == "opt_in":
        if verify_opt_in(example):
            return True, "ok"
        return False, "opt_in_proof_invalid"
    if example.permission == "private":
        return False, "permission_private"
    return False, "permission_unknown"


def training_eligibility(
    example: Example,
    verification: Verification,
    *,
    outside_only: bool = True,
) -> tuple[bool, str]:
    """Gate for shared training: verified + permissioned + outside evidence.

    Payment is not an argument and cannot influence this decision.
    """
    if not verification.passed:
        return False, "verification_failed"
    if outside_only and example.source not in OUTSIDE_EVIDENCE_SOURCES:
        return False, "not_outside_evidence"
    ok, reason = check_permission(example)
    if not ok:
        return False, reason
    if output_digest(example.completion) != verification.output_sha256:
        return False, "output_digest_mismatch"
    return True, "eligible"


# ---------------------------------------------------------------------------
# Untrusted text fencing
# ---------------------------------------------------------------------------

_FENCE_LABEL_RE = re.compile(r"^[A-Za-z0-9_:-]{1,64}$")


def fence_untrusted(text: str, label: str = "untrusted") -> str:
    """Fence untrusted text so it cannot break out of its delimiter.

    XML-escapes &, <, > and strips control characters other than newline/tab.
    """
    if not isinstance(text, str):
        raise TypeError("fence_untrusted expects str")
    if not _FENCE_LABEL_RE.match(label):
        raise ValueError(f"invalid fence label {label!r}")
    safe = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    safe = "".join(ch for ch in safe if ch in "\n\t" or ord(ch) >= 32)
    return f'<{label} trust="none" fence="{FENCE_VERSION}">\n{safe}\n</{label}>'


def unfence_untrusted(fenced: str, label: str = "untrusted") -> str:
    """Reverse ``fence_untrusted`` (exact for well-formed fences)."""
    if not _FENCE_LABEL_RE.match(label):
        raise ValueError(f"invalid fence label {label!r}")
    prefix = f'<{label} trust="none" fence="{FENCE_VERSION}">\n'
    suffix = f'\n</{label}>'
    if not (fenced.startswith(prefix) and fenced.endswith(suffix)):
        raise ValueError("text is not a well-formed fence")
    inner = fenced[len(prefix) : -len(suffix)]
    return (
        inner.replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&amp;", "&")
    )


# ---------------------------------------------------------------------------
# §6 Trust ledger
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TrustParams:
    """Frozen trust parameters (schema v1): EMA alpha, inactivity decay epochs."""

    alpha: float = 0.2
    decay_epochs: int = 10
    slots_per_epoch: int = SOLANA_SLOTS_PER_EPOCH
    initial_trust: float = 0.0
    schema: str = TRUST_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema != TRUST_SCHEMA_VERSION:
            raise SchemaError(f"trust.schema: expected {TRUST_SCHEMA_VERSION!r}")
        if not isinstance(self.alpha, (int, float)) or isinstance(self.alpha, bool):
            raise SchemaError("trust.alpha: expected float in (0, 1]")
        if not (0.0 < float(self.alpha) <= 1.0) or not math.isfinite(float(self.alpha)):
            raise SchemaError("trust.alpha: expected finite float in (0, 1]")
        if not _is_int(self.decay_epochs) or self.decay_epochs < 1:
            raise SchemaError("trust.decay_epochs: expected integer >= 1")
        if not _is_int(self.slots_per_epoch) or self.slots_per_epoch < 1:
            raise SchemaError("trust.slots_per_epoch: expected integer >= 1")
        if not (0.0 <= float(self.initial_trust) <= 1.0):
            raise SchemaError("trust.initial_trust: expected float in [0, 1]")

    def to_dict(self) -> dict:
        return {
            "alpha": float(self.alpha),
            "decay_epochs": self.decay_epochs,
            "slots_per_epoch": self.slots_per_epoch,
            "initial_trust": float(self.initial_trust),
            "schema": self.schema,
        }


@dataclass
class TrustEntry:
    """Per-expert trust state.  Never deleted, even when decayed to 0."""

    expert_id: str
    ema: float
    last_verified_epoch: int
    last_verified_slot: int
    verified_calls: int = 0
    verified_correct: int = 0
    verified_incorrect: int = 0
    last_manifest_hash: Optional[str] = None
    slashable: bool = False
    slash_reasons: list[str] = field(default_factory=list)
    history: list[dict] = field(default_factory=list)


@dataclass(frozen=True)
class SlashEvent:
    """Deterministic mismatch evidence: marks expert stake slashable."""

    expert_id: str
    record_id: str
    reason: str
    slot: int
    epoch: int
    expected_sha256: Optional[str]
    actual_sha256: Optional[str]

    def to_dict(self) -> dict:
        return {
            "expert_id": self.expert_id,
            "record_id": self.record_id,
            "reason": self.reason,
            "slot": self.slot,
            "epoch": self.epoch,
            "expected_sha256": self.expected_sha256,
            "actual_sha256": self.actual_sha256,
        }


def _round(value: float, digits: int = 12) -> float:
    return round(float(value), digits)


class TrustLedger:
    """Trust = EMA of verified-correct outcomes only, with inactivity decay.

    * A new expert starts at ``initial_trust`` (default 0.0, gated out).
    * Each verified outcome updates the EMA: ``ema = (1-alpha)*effective + alpha*outcome``
      where outcome is 1 for verification.passed and 0 otherwise, and
      ``effective = ema_base * max(0, 1 - elapsed_epochs/decay_epochs)``.
    * After ``decay_epochs`` epochs without a verified call, effective trust is
      exactly 0.0; the entry and its counters remain in the ledger (no delete).
    * Payment is never read; impossible to make dollars buy trust.
    """

    def __init__(
        self,
        params: Optional[TrustParams] = None,
        *,
        alpha: Optional[float] = None,
        decay_epochs: Optional[int] = None,
        slots_per_epoch: Optional[int] = None,
        initial_trust: Optional[float] = None,
    ) -> None:
        if params is not None:
            if any(v is not None for v in (alpha, decay_epochs, slots_per_epoch, initial_trust)):
                raise TypeError("pass either params= or individual trust keyword args, not both")
            self.params = params
        else:
            kwargs: dict[str, Any] = {}
            if alpha is not None:
                kwargs["alpha"] = alpha
            if decay_epochs is not None:
                kwargs["decay_epochs"] = decay_epochs
            if slots_per_epoch is not None:
                kwargs["slots_per_epoch"] = slots_per_epoch
            if initial_trust is not None:
                kwargs["initial_trust"] = initial_trust
            self.params = TrustParams(**kwargs)
        self._entries: dict[str, TrustEntry] = {}
        self._clock: int = 0  # highest epoch observed
        self._seen_records: set[str] = set()
        self._records: list[dict] = []
        self._slash_events: list[SlashEvent] = []
        self._slash_by_key: dict[tuple[str, str, str], SlashEvent] = {}

    # -- clock ---------------------------------------------------------
    @property
    def current_epoch(self) -> int:
        return self._clock

    def epoch_for_slot(self, slot: int) -> int:
        if not _is_int(slot) or slot < 0:
            raise SchemaError("slot must be a non-negative integer")
        return slot // self.params.slots_per_epoch

    # -- trust query ---------------------------------------------------
    def trust(self, expert_id: str, epoch: Optional[int] = None) -> float:
        entry = self._entries.get(expert_id)
        if entry is None:
            return 0.0
        at = self._clock if epoch is None else epoch
        if not _is_int(at) or at < 0:
            raise ValueError("epoch must be a non-negative integer")
        elapsed = max(0, at - entry.last_verified_epoch)
        if elapsed >= self.params.decay_epochs:
            return 0.0
        factor = 1.0 - (elapsed / self.params.decay_epochs)
        return entry.ema * factor

    def trust_weights(self, epoch: Optional[int] = None) -> dict[str, float]:
        return {expert: self.trust(expert, epoch) for expert in sorted(self._entries)}

    def entry(self, expert_id: str) -> Optional[TrustEntry]:
        return self._entries.get(expert_id)

    def experts(self) -> tuple[str, ...]:
        return tuple(sorted(self._entries))

    def __len__(self) -> int:
        return len(self._entries)

    # -- updates -------------------------------------------------------
    def record_outcome(
        self,
        expert_id: str,
        passed: bool,
        epoch: int,
        *,
        slot: Optional[int] = None,
        manifest_hash: Optional[str] = None,
        record_id: Optional[str] = None,
    ) -> TrustEntry:
        """Feed one verified outcome (passed True/False) into the EMA."""
        if not isinstance(expert_id, str) or not expert_id:
            raise SchemaError("expert_id: expected non-empty string")
        if not isinstance(passed, bool):
            raise SchemaError("passed: expected bool")
        if not _is_int(epoch) or epoch < 0:
            raise SchemaError("epoch: expected non-negative integer")
        if slot is not None and (not _is_int(slot) or slot < 0):
            raise SchemaError("slot: expected non-negative integer or None")

        entry = self._entries.get(expert_id)
        if entry is None:
            previous = float(self.params.initial_trust)
        else:
            previous = self.trust(expert_id, epoch)
        outcome = 1.0 if passed else 0.0
        alpha = float(self.params.alpha)
        new_ema = (1.0 - alpha) * previous + alpha * outcome

        if entry is None:
            entry = TrustEntry(
                expert_id=expert_id,
                ema=new_ema,
                last_verified_epoch=epoch,
                last_verified_slot=-1 if slot is None else slot,
                last_manifest_hash=manifest_hash,
            )
            self._entries[expert_id] = entry
        else:
            entry.ema = new_ema
            entry.last_verified_epoch = epoch
            if slot is not None:
                entry.last_verified_slot = slot
            if manifest_hash is not None:
                entry.last_manifest_hash = manifest_hash

        entry.verified_calls += 1
        if passed:
            entry.verified_correct += 1
        else:
            entry.verified_incorrect += 1
        entry.history.append(
            {
                "type": "verified",
                "epoch": epoch,
                "slot": slot,
                "outcome": 1 if passed else 0,
                "ema": _round(new_ema),
                "trust": _round(new_ema),
                "record_id": record_id,
            }
        )
        self._clock = max(self._clock, epoch)
        return entry

    def record(self, receipt_or_view: Any) -> TrustEntry:
        """Record one receipt/view using ONLY verification + slot.

        Idempotent per payment-blind record_id: replaying the same verified
        record cannot double-count trust.  ``.payment`` is never accessed.
        """
        view = as_verified_record(receipt_or_view)
        rid = view.record_id
        expert_id = view.slot.expert_id
        if rid in self._seen_records:
            return self._entries[expert_id]
        self._seen_records.add(rid)
        epoch = self.epoch_for_slot(view.slot.slot)
        entry = self.record_outcome(
            expert_id,
            view.verification.passed,
            epoch,
            slot=view.slot.slot,
            manifest_hash=view.slot.manifest_hash,
            record_id=rid,
        )
        self._records.append(
            {
                "record_id": rid,
                "expert_id": expert_id,
                "epoch": epoch,
                "slot": view.slot.slot,
                "passed": view.verification.passed,
                "kind": view.verification.kind,
            }
        )
        return entry

    def mark_slashable(
        self,
        expert_id: str,
        record_id: str,
        reason: str,
        *,
        slot: int,
        epoch: Optional[int] = None,
        expected_sha256: Optional[str] = None,
        actual_sha256: Optional[str] = None,
    ) -> SlashEvent:
        """Deterministically mark an expert slashable and zero its trust.

        Idempotent on (expert_id, record_id, reason): repeated checks return the
        same SlashEvent rather than appending duplicates.
        """
        if not isinstance(expert_id, str) or not expert_id:
            raise SchemaError("expert_id: expected non-empty string")
        if not isinstance(record_id, str) or not record_id:
            raise SchemaError("record_id: expected non-empty string")
        if not isinstance(reason, str) or not reason:
            raise SchemaError("reason: expected non-empty string")
        if not _is_int(slot) or slot < 0:
            raise SchemaError("slot: expected non-negative integer")
        if epoch is None:
            epoch = self.epoch_for_slot(slot)
        if not _is_int(epoch) or epoch < 0:
            raise SchemaError("epoch: expected non-negative integer or None")

        key = (expert_id, record_id, reason)
        existing = self._slash_by_key.get(key)
        if existing is not None:
            return existing

        entry = self._entries.get(expert_id)
        if entry is None:
            entry = TrustEntry(
                expert_id=expert_id,
                ema=0.0,
                last_verified_epoch=epoch,
                last_verified_slot=slot,
            )
            self._entries[expert_id] = entry
        entry.ema = 0.0
        entry.slashable = True
        if reason not in entry.slash_reasons:
            entry.slash_reasons.append(reason)
        entry.history.append(
            {
                "type": "slash",
                "epoch": epoch,
                "slot": slot,
                "reason": reason,
                "record_id": record_id,
            }
        )

        event = SlashEvent(
            expert_id=expert_id,
            record_id=record_id,
            reason=reason,
            slot=slot,
            epoch=epoch,
            expected_sha256=expected_sha256,
            actual_sha256=actual_sha256,
        )
        self._slash_by_key[key] = event
        self._slash_events.append(event)
        self._clock = max(self._clock, epoch)
        return event

    @property
    def slash_events(self) -> tuple[SlashEvent, ...]:
        return tuple(self._slash_events)

    @property
    def records(self) -> tuple[dict, ...]:
        return tuple(dict(r) for r in self._records)

    def snapshot(self, epoch: Optional[int] = None) -> dict:
        """JSON-serializable view of all entries (including decayed ones)."""
        at = self._clock if epoch is None else epoch
        if not _is_int(at) or at < 0:
            raise ValueError("epoch must be a non-negative integer")
        entries: dict[str, dict] = {}
        for expert_id in sorted(self._entries):
            entry = self._entries[expert_id]
            elapsed = max(0, at - entry.last_verified_epoch)
            entries[expert_id] = {
                "ema": _round(entry.ema),
                "trust": _round(self.trust(expert_id, at)),
                "decayed": elapsed >= self.params.decay_epochs,
                "epochs_since_last_verified": elapsed,
                "verified_calls": entry.verified_calls,
                "verified_correct": entry.verified_correct,
                "verified_incorrect": entry.verified_incorrect,
                "slashable": entry.slashable,
                "slash_reasons": list(entry.slash_reasons),
                "last_verified_epoch": entry.last_verified_epoch,
                "last_verified_slot": entry.last_verified_slot,
                "last_manifest_hash": entry.last_manifest_hash,
            }
        return {
            "schema": TRUST_SCHEMA_VERSION,
            "params": self.params.to_dict(),
            "epoch": at,
            "entries": entries,
            "slash_events": [event.to_dict() for event in self._slash_events],
        }


# ---------------------------------------------------------------------------
# §6 Slot-hash-seeded spot checks
# ---------------------------------------------------------------------------


def spot_check_rank(
    record_id: str,
    *,
    slot: int,
    block_hash: str,
    salt: str = "",
) -> str:
    """Deterministic rank key for spot-check selection (payment-blind)."""
    if not _is_int(slot) or slot < 0:
        raise SchemaError("slot: expected non-negative integer")
    _require_block_hash(block_hash)
    if not isinstance(salt, str):
        raise SchemaError("salt: expected str")
    payload = f"holoio.spotcheck.rank.v1:{slot}:{block_hash}:{salt}:{record_id}"
    return sha256_hex(payload.encode("utf-8"))


def select_spot_checks(
    records: Iterable[Any],
    *,
    k: int,
    slot: int,
    block_hash: str,
    salt: str = "",
) -> list[VerifiedRecord]:
    """Select up to ``k`` records deterministically from the slot hash.

    Selection is order-independent (input sorted by payment-blind record_id),
    payment-blind, and independent of Python's RNG implementation.
    """
    if not _is_int(k) or k < 0:
        raise SchemaError("k: expected non-negative integer")
    if not _is_int(slot) or slot < 0:
        raise SchemaError("slot: expected non-negative integer")
    _require_block_hash(block_hash)
    unique: dict[str, VerifiedRecord] = {}
    for item in records:
        view = as_verified_record(item)
        unique.setdefault(view.record_id, view)
    if k == 0 or not unique:
        return []
    ranked = sorted(
        (
            spot_check_rank(rid, slot=slot, block_hash=block_hash, salt=salt),
            rid,
        )
        for rid in unique
    )
    return [unique[rid] for _, rid in ranked[:k]]


@dataclass(frozen=True)
class SpotCheckOutcome:
    record_id: str
    expert_id: str
    example_id: str
    slot: int
    matched: bool
    expected_sha256: str
    actual_sha256: Optional[str]
    error: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "record_id": self.record_id,
            "expert_id": self.expert_id,
            "example_id": self.example_id,
            "slot": self.slot,
            "matched": self.matched,
            "expected_sha256": self.expected_sha256,
            "actual_sha256": self.actual_sha256,
            "error": self.error,
        }


@dataclass(frozen=True)
class SpotCheckReport:
    check_slot: int
    block_hash: str
    selected_record_ids: tuple[str, ...]
    outcomes: tuple[SpotCheckOutcome, ...]
    slash_events: tuple[SlashEvent, ...]

    @property
    def mismatches(self) -> tuple[SpotCheckOutcome, ...]:
        return tuple(
            o for o in self.outcomes if not o.matched and o.error is None
        )

    @property
    def errors(self) -> tuple[SpotCheckOutcome, ...]:
        return tuple(o for o in self.outcomes if o.error is not None)

    @property
    def ok(self) -> bool:
        return all(o.matched for o in self.outcomes) and not self.errors

    def to_dict(self) -> dict:
        return {
            "check_slot": self.check_slot,
            "block_hash": self.block_hash,
            "selected_record_ids": list(self.selected_record_ids),
            "outcomes": [o.to_dict() for o in self.outcomes],
            "mismatch_record_ids": [o.record_id for o in self.mismatches],
            "error_record_ids": [o.record_id for o in self.errors],
            "slash_events": [e.to_dict() for e in self.slash_events],
            "ok": self.ok,
        }

    def digest(self) -> str:
        return sha256_json(self.to_dict())


def run_spot_checks(
    records: Iterable[Any],
    store: OffChainStore,
    reference_fn: Any,
    *,
    k: int,
    slot: int,
    block_hash: str,
    ledger: Optional[TrustLedger] = None,
    salt: str = "",
    epoch: Optional[int] = None,
) -> SpotCheckReport:
    """Sample ``k`` records by slot hash and replay them on a reference node.

    Deterministic mismatch (reference output digest != verification.output_sha256)
    marks the expert slashable via ``ledger.mark_slashable``.  Missing examples
    or reference errors are reported as errors and do NOT slash (cannot prove a
    mismatch).  Payment is never read.
    """
    selected = select_spot_checks(
        records, k=k, slot=slot, block_hash=block_hash, salt=salt
    )
    outcomes: list[SpotCheckOutcome] = []
    slash_events: list[SlashEvent] = []
    for view in selected:
        verification = view.verification
        expert_id = view.slot.expert_id
        expected = verification.output_sha256
        example = store.get(verification.example_id)
        actual: Optional[str] = None
        error: Optional[str] = None
        matched = False
        if example is None:
            error = "example_missing"
        else:
            try:
                reference_output = reference_fn(example.prompt)
            except Exception as exc:  # reference node failure -> not a slash
                error = f"reference_error:{type(exc).__name__}"
            else:
                actual = output_digest(reference_output)
                matched = actual == expected
        outcomes.append(
            SpotCheckOutcome(
                record_id=view.record_id,
                expert_id=expert_id,
                example_id=verification.example_id,
                slot=view.slot.slot,
                matched=matched,
                expected_sha256=expected,
                actual_sha256=actual,
                error=error,
            )
        )
        if error is None and not matched and ledger is not None:
            event_epoch = (
                epoch if epoch is not None else ledger.epoch_for_slot(slot)
            )
            event = ledger.mark_slashable(
                expert_id,
                view.record_id,
                "spot_check_mismatch",
                slot=slot,
                epoch=event_epoch,
                expected_sha256=expected,
                actual_sha256=actual,
            )
            slash_events.append(event)
    return SpotCheckReport(
        check_slot=slot,
        block_hash=block_hash,
        selected_record_ids=tuple(v.record_id for v in selected),
        outcomes=tuple(outcomes),
        slash_events=tuple(slash_events),
    )


# ---------------------------------------------------------------------------
# §0/§3 Slot-order replay of permissioned, verified examples
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ReplayItem:
    order: int
    record_id: str
    example_id: str
    expert_id: str
    slot: int
    manifest_hash: str
    output_sha256: str
    permission: str
    source: str
    prompt_fenced: str
    completion: str

    def to_dict(self) -> dict:
        return {
            "order": self.order,
            "record_id": self.record_id,
            "example_id": self.example_id,
            "expert_id": self.expert_id,
            "slot": self.slot,
            "manifest_hash": self.manifest_hash,
            "output_sha256": self.output_sha256,
            "permission": self.permission,
            "source": self.source,
            "prompt_fenced": self.prompt_fenced,
            "completion": self.completion,
        }


@dataclass(frozen=True)
class RejectedReceipt:
    record_id: str
    example_id: str
    expert_id: str
    slot: int
    reason: str

    def to_dict(self) -> dict:
        return {
            "record_id": self.record_id,
            "example_id": self.example_id,
            "expert_id": self.expert_id,
            "slot": self.slot,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class ReplayResult:
    items: tuple[ReplayItem, ...]
    rejected: tuple[RejectedReceipt, ...]
    receipts_seen: int
    unique_records: int

    def training_pairs(self) -> list[tuple[str, str]]:
        return [(item.prompt_fenced, item.completion) for item in self.items]

    def to_dict(self) -> dict:
        return {
            "receipts_seen": self.receipts_seen,
            "unique_records": self.unique_records,
            "items": [item.to_dict() for item in self.items],
            "rejected": [r.to_dict() for r in self.rejected],
        }


def replay_verified_examples(
    store: OffChainStore,
    receipts: Iterable[Any],
    *,
    ledger: Optional[TrustLedger] = None,
    outside_only: bool = True,
    fence: bool = True,
) -> ReplayResult:
    """Replay permissioned, verified examples in finalized slot order.

    * Records are sorted by ``(slot.slot, payment-blind record_id)``; input
      order and payment never affect output order.
    * Every unique record updates the trust ledger (if supplied) in slot order,
      including failed verifications (which count as outcome 0).
    * Only receipts with ``verification.passed`` whose off-chain example is
      public or validly opted-in (and has matching completion digest, and by
      default comes from outside evidence) enter ``items``.
    * Paid-but-wrong receipts are rejected and never enter training or raise
      trust.  Prompts are fenced before entering training material.
    """
    views: list[VerifiedRecord] = [as_verified_record(r) for r in receipts]
    indexed = list(enumerate(views))
    indexed.sort(key=lambda pair: (pair[1].slot.slot, pair[1].record_id, pair[0]))
    sorted_views = [view for _, view in indexed]

    if ledger is not None:
        for view in sorted_views:
            ledger.record(view)

    seen: set[str] = set()
    items: list[ReplayItem] = []
    rejected: list[RejectedReceipt] = []
    for view in sorted_views:
        verification = view.verification
        slot = view.slot
        rid = view.record_id
        if rid in seen:
            rejected.append(
                RejectedReceipt(
                    record_id=rid,
                    example_id=verification.example_id,
                    expert_id=slot.expert_id,
                    slot=slot.slot,
                    reason="duplicate_record",
                )
            )
            continue
        seen.add(rid)
        example = store.get(verification.example_id)
        if example is None:
            rejected.append(
                RejectedReceipt(
                    record_id=rid,
                    example_id=verification.example_id,
                    expert_id=slot.expert_id,
                    slot=slot.slot,
                    reason="example_missing",
                )
            )
            continue
        eligible, reason = training_eligibility(
            example, verification, outside_only=outside_only
        )
        if not eligible:
            rejected.append(
                RejectedReceipt(
                    record_id=rid,
                    example_id=verification.example_id,
                    expert_id=slot.expert_id,
                    slot=slot.slot,
                    reason=reason,
                )
            )
            continue
        prompt_fenced = (
            fence_untrusted(example.prompt, label="untrusted_prompt")
            if fence
            else example.prompt
        )
        items.append(
            ReplayItem(
                order=len(items),
                record_id=rid,
                example_id=example.example_id,
                expert_id=slot.expert_id,
                slot=slot.slot,
                manifest_hash=slot.manifest_hash,
                output_sha256=verification.output_sha256,
                permission=example.permission,
                source=example.source,
                prompt_fenced=prompt_fenced,
                completion=example.completion,
            )
        )
    return ReplayResult(
        items=tuple(items),
        rejected=tuple(rejected),
        receipts_seen=len(views),
        unique_records=len(seen),
    )


# ---------------------------------------------------------------------------
# §8 Anti-collapse: outside-evidence-only diversity tracking
# ---------------------------------------------------------------------------

_TOKEN_RE = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True)
class DiversityParams:
    """Thresholds for the deterministic lexical diversity proxy."""

    ngram_n: int = 2
    min_entropy_ratio: float = 0.5
    min_outside_fraction: float = 0.25
    max_self_generated_fraction: float = 0.0
    max_entropy_drop: float = 0.5

    def __post_init__(self) -> None:
        if not _is_int(self.ngram_n) or self.ngram_n < 1 or self.ngram_n > 5:
            raise SchemaError("diversity.ngram_n: expected integer in 1..5")
        for name in (
            "min_entropy_ratio",
            "min_outside_fraction",
            "max_self_generated_fraction",
            "max_entropy_drop",
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
                raise SchemaError(f"diversity.{name}: expected finite number")
            if value < 0:
                raise SchemaError(f"diversity.{name}: must be >= 0")

    def to_dict(self) -> dict:
        return {
            "ngram_n": self.ngram_n,
            "min_entropy_ratio": float(self.min_entropy_ratio),
            "min_outside_fraction": float(self.min_outside_fraction),
            "max_self_generated_fraction": float(self.max_self_generated_fraction),
            "max_entropy_drop": float(self.max_entropy_drop),
        }


def _features(text: str, n: int) -> list[tuple[str, ...] | str]:
    """Deterministic features: word n-grams, char trigram fallback for tiny text."""
    tokens = _TOKEN_RE.findall(text.lower())
    if len(tokens) >= n:
        return [tuple(tokens[i : i + n]) for i in range(len(tokens) - n + 1)]
    stripped = text.lower()
    if len(stripped) >= 3:
        return [stripped[i : i + 3] for i in range(len(stripped) - 2)]
    return [stripped] if stripped else []


def _entropy(counts: Counter) -> float:
    total = sum(counts.values())
    if total <= 0:
        return 0.0
    entropy = 0.0
    for count in counts.values():
        if count > 0:
            p = count / total
            entropy -= p * math.log2(p)
    return entropy


class DiversityTracker:
    """Per-pool diversity against a held-out external text set (§8).

    Tracks lexical n-gram entropy of observed training text relative to the
    held-out external set, outside-evidence fraction, self-generated fraction,
    and entropy drop between epochs.  Market traffic (``market_event``) and
    ``self_generated`` data do NOT count as outside evidence.  ``stop_training``
    is True if any safety trigger fires.
    """

    def __init__(
        self,
        pool_id: str,
        external_texts: Iterable[str],
        *,
        params: Optional[DiversityParams] = None,
    ) -> None:
        if not isinstance(pool_id, str) or not pool_id.strip():
            raise SchemaError("pool_id: expected non-empty string")
        self.pool_id = pool_id
        self.params = params if params is not None else DiversityParams()
        self._external_texts: tuple[str, ...] = tuple(external_texts)
        for text in self._external_texts:
            if not isinstance(text, str):
                raise TypeError("external_texts must contain str")
        ext_counts: Counter = Counter()
        for text in self._external_texts:
            ext_counts.update(_features(text, self.params.ngram_n))
        self._external_counts = ext_counts
        self._external_features = set(ext_counts.keys())
        self._external_entropy = _entropy(ext_counts)
        self._observations: list[tuple[str, str]] = []
        self._history: list[dict] = []

    @property
    def external_entropy(self) -> float:
        return self._external_entropy

    @property
    def observation_count(self) -> int:
        return len(self._observations)

    @property
    def history(self) -> tuple[dict, ...]:
        return tuple(dict(h) for h in self._history)

    def observe(self, text: str, source: str) -> "DiversityTracker":
        if not isinstance(text, str):
            raise TypeError("text must be str")
        if source not in ALL_SOURCES:
            raise SchemaError(
                f"source: expected one of {ALL_SOURCES}, got {source!r}"
            )
        self._observations.append((text, source))
        return self

    def observe_items(self, items: Iterable[ReplayItem]) -> "DiversityTracker":
        for item in items:
            self.observe(item.prompt_fenced + "\n" + item.completion, item.source)
        return self

    def evaluate(self, epoch: int = 0) -> dict:
        if not _is_int(epoch) or epoch < 0:
            raise SchemaError("epoch: expected non-negative integer")
        train_counts: Counter = Counter()
        for text, _source in self._observations:
            train_counts.update(_features(text, self.params.ngram_n))
        train_entropy = _entropy(train_counts)
        n = len(self._observations)
        if n:
            outside = sum(
                1 for _, s in self._observations if s in OUTSIDE_EVIDENCE_SOURCES
            ) / n
            self_generated = sum(
                1 for _, s in self._observations if s == "self_generated"
            ) / n
            market = sum(
                1 for _, s in self._observations if s == "market_event"
            ) / n
        else:
            outside = 0.0
            self_generated = 0.0
            market = 0.0

        external_entropy = self._external_entropy
        entropy_ratio = (
            train_entropy / external_entropy if external_entropy > 0 else 0.0
        )
        train_features = set(train_counts.keys())
        novelty = (
            len(train_features - self._external_features) / len(train_features)
            if train_features
            else 0.0
        )
        coverage = (
            len(train_features & self._external_features)
            / len(self._external_features)
            if self._external_features
            else 0.0
        )

        reasons: list[str] = []
        if not self._external_texts or external_entropy <= 0.0:
            reasons.append("no_external_reference")
        entropy_drop = 0.0
        if n == 0:
            reasons.append("no_observations")
        else:
            if outside < self.params.min_outside_fraction:
                reasons.append("insufficient_outside_evidence")
            if self_generated > self.params.max_self_generated_fraction:
                reasons.append("self_generated_loop")
            if (
                external_entropy > 0.0
                and entropy_ratio < self.params.min_entropy_ratio
            ):
                reasons.append("entropy_collapse_vs_external")
            if self._history:
                previous = self._history[-1]
                previous_entropy = float(previous["train_entropy"])
                if previous_entropy > 0.0:
                    entropy_drop = (previous_entropy - train_entropy) / previous_entropy
                if entropy_drop > self.params.max_entropy_drop:
                    reasons.append("entropy_drop_between_epochs")

        report = {
            "schema": DIVERSITY_SCHEMA_VERSION,
            "pool_id": self.pool_id,
            "epoch": epoch,
            "observations": n,
            "outside_evidence_fraction": _round(outside, 6),
            "self_generated_fraction": _round(self_generated, 6),
            "market_fraction": _round(market, 6),
            "train_entropy": _round(train_entropy, 6),
            "external_entropy": _round(external_entropy, 6),
            "entropy_ratio": _round(entropy_ratio, 6),
            "entropy_drop": _round(entropy_drop, 6),
            "novelty": _round(novelty, 6),
            "external_coverage": _round(coverage, 6),
            "stop_training": bool(reasons),
            "reasons": reasons,
            "params": self.params.to_dict(),
        }
        self._history.append(dict(report))
        return report


__all__ = [
    "SCHEMA_VERSION",
    "TRUST_SCHEMA_VERSION",
    "DIVERSITY_SCHEMA_VERSION",
    "FENCE_VERSION",
    "VERIFICATION_KINDS",
    "PAYMENT_OUTCOMES",
    "PERMISSIONS",
    "OUTSIDE_EVIDENCE_SOURCES",
    "ALL_SOURCES",
    "SOLANA_SLOTS_PER_EPOCH",
    "ReceiptError",
    "SchemaError",
    "IntegrityError",
    "canonical_json",
    "canonical_bytes",
    "sha256_hex",
    "sha256_json",
    "output_digest",
    "Payment",
    "Verification",
    "SlotRef",
    "VerifiedRecord",
    "Receipt",
    "as_verified_record",
    "opt_in_message",
    "sign_opt_in",
    "Example",
    "OffChainStore",
    "verify_opt_in",
    "check_permission",
    "training_eligibility",
    "fence_untrusted",
    "unfence_untrusted",
    "TrustParams",
    "TrustEntry",
    "TrustLedger",
    "SlashEvent",
    "spot_check_rank",
    "select_spot_checks",
    "SpotCheckOutcome",
    "SpotCheckReport",
    "run_spot_checks",
    "ReplayItem",
    "RejectedReceipt",
    "ReplayResult",
    "replay_verified_examples",
    "DiversityParams",
    "DiversityTracker",
]
