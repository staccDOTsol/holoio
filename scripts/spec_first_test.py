#!/usr/bin/env python3
"""SPEC section 10 "First test" -- self-contained end-to-end runnable harness.

This script implements the five required pieces of the HoloIO-Swarm first test
using only the Python standard library, NumPy and `cryptography` (Ed25519):

  1. a read-only Holosol-like lane mock, one exact schema checker (receipt +
     manifest schemas with canonical hashing) and two same-base adapters;
  2. slot-ordered replay of permissioned + independently verified examples;
  3. a real small numeric demo comparing base vs Arrow vs Arrow+GenKnowSub on
     later held-out lane slots, with accuracy / routing cost metrics and a
     gating ablation;
  4. injection of one paid-but-wrong receipt proving it never enters training
     and never raises trust;
  5. promotion of one signed manifest at a mock finalized slot while an
     in-flight request remains pinned to the old manifest.

Everything is deterministic (fixed seed) and produces machine-readable results
at results/spec_first_test.json.  No other worker directories are imported.

Run:
    /Users/stacc/holoio/.venv/bin/python scripts/spec_first_test.py \
        --out results/spec_first_test.json
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import pathlib
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

import numpy as np
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent

# Local helper module in scripts/ (no dependency on other worker directories).
if str(pathlib.Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import spec_first_test_ext as ext  # noqa: E402

# Clean API re-exports so the main agent can wire one module into the swarm stack.
cbor_encode = ext.cbor_encode
trace_hash_cbor = ext.trace_hash_cbor
merkle_root = ext.merkle_root
merkle_proof = ext.merkle_proof
verify_merkle_proof = ext.verify_merkle_proof
make_cairn = ext.make_cairn
cairn_id = ext.cairn_id
validate_cairn = ext.validate_cairn_exact
validate_f_manifest = ext.validate_f_manifest_exact
verify_evidence_from_cairns = ext.verify_evidence_from_cairns
f_manifest_from_cairns = ext.f_manifest_from_cairns
build_swarm_receipt = ext.build_swarm_receipt
verify_swarm_receipt = ext.verify_swarm_receipt
required_stake_sol = ext.required_stake_sol
compute_audit_beacon = ext.compute_audit_beacon
SwarmSigner = ext.SwarmSigner
run_item6 = ext.run_item6
run_item7 = ext.run_item7
run_item8 = ext.run_item8
run_fitness_addon = ext.run_fitness_addon
run_v09_checks = ext.run_v09_checks
run_v10_measurements = ext.run_v10_measurements
run_swarm_stack = ext.run_swarm_stack

# ---------------------------------------------------------------------------
# Constants (frozen for this first test)
# ---------------------------------------------------------------------------
RECEIPT_SCHEMA_VERSION = "holoio-swarm-receipt-v1"
MANIFEST_SCHEMA_VERSION = "holoio-swarm-manifest-v1"
LANE_ID = "holosol-mock-1"
FIXTURE_VERSION = "holoio-swarm-lane-fixture-v1"
SEED = 20261216

DIM = 16
CLASSES = 4
N_BASE_CORPUS = 1200
N_TRAIN_PER_DOMAIN = 240
N_HELDOUT_PER_DOMAIN = 120
TRAIN_SLOTS = (0, 11)        # inclusive
HELDOUT_SLOTS = (12, 17)     # inclusive
TRAIN_SLOT_END = 12          # exclusive
TOTAL_SLOTS = 18
RECEIPTS_PER_SLOT_PER_DOMAIN = 20

# Synthetic numeric demo parameters (predeclared; sensitivity table reported)
RESIDUAL_SCALE = 3.0
GENERAL_SCALE = 0.7
COMMON_MEAN_NORM = 25.0
BASE_RIDGE_LAMBDA = 1e-2
ADAPTER_STEPS = 1500
ADAPTER_LR = 1.5
ADAPTER_LAMBDA = 5e-4
ROUTING_TOP_K = 2
ROUTING_TAU = 0.05

# Trust ledger parameters (frozen in every manifest under trust_params)
TRUST_PARAMS = {
    "ema_alpha": 0.02,
    "decay_per_epoch": 0.995,
    "bootstrap": 0.5,
}

# Data-hygiene check: only these reason codes may reject a valid-schema receipt
EXPECTED_REJECT_REASONS = {
    "not_permissioned",
    "reference_hash_mismatch",
    "verifier_reported_not_verified",
    "answer_mismatch",
}


# ---------------------------------------------------------------------------
# Canonical JSON / hashing helpers
# ---------------------------------------------------------------------------
def canonical_json(obj) -> str:
    """Deterministic JSON: sorted keys, no whitespace, no NaN/Infinity."""
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )


def sha256_hex(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def canonical_hash(obj) -> str:
    return sha256_hex(canonical_json(obj))


def weights_hash(weights: np.ndarray) -> str:
    """Hash a NumPy weight matrix including dtype/shape (cross-platform stable)."""
    arr = np.ascontiguousarray(weights, dtype=np.float64)
    h = hashlib.sha256()
    h.update(b"holoio-swarm-weights-f64|")
    h.update(str(arr.shape).encode("ascii"))
    h.update(b"|")
    h.update(arr.tobytes())
    return h.hexdigest()


def example_reference_hash(example: dict) -> str:
    """The reference verifier's deterministic answer proof for an example."""
    return canonical_hash(
        {
            "example_id": example["example_id"],
            "domain": example["domain"],
            "features": example["features"],
            "label": example["label"],
        }
    )


# ---------------------------------------------------------------------------
# Exact schema checker (one checker for both receipts and manifests)
# ---------------------------------------------------------------------------
@dataclass
class ValidationResult:
    ok: bool
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"ok": self.ok, "errors": list(self.errors)}


class ExactSchemaChecker:
    """Exact, strict schema validation (no extra keys, no coercion).

    One checker instance validates both receipt and manifest objects, so the
    harness has exactly one schema-checking component.
    """

    RECEIPT_TOP_KEYS = (
        "schema_version",
        "receipt_id",
        "payment",
        "verification",
        "slot",
    )
    PAYMENT_KEYS = ("payer", "amount_units", "currency", "tx_sig")
    VERIFICATION_KEYS = (
        "verified",
        "verifier",
        "method",
        "answer",
        "checked_at_slot",
        "reference_hash",
    )
    SLOT_KEYS = ("lane", "slot", "example")
    EXAMPLE_KEYS = (
        "example_id",
        "domain",
        "permissioned",
        "features",
        "label",
        "prompt_hash",
    )
    MANIFEST_TOP_KEYS = (
        "schema_version",
        "manifest_id",
        "adapter_id",
        "base_hash",
        "adapter_hash",
        "fingerprint_hash",
        "example_count",
        "issued_at_slot",
        "version",
        "trust_params",
        "signer",
        "signature",
    )
    TRUST_PARAM_KEYS = ("ema_alpha", "decay_per_epoch", "bootstrap")

    # -- primitive helpers -------------------------------------------------
    @staticmethod
    def _is_int(v) -> bool:
        return isinstance(v, int) and not isinstance(v, bool)

    @staticmethod
    def _is_num(v) -> bool:
        return (
            isinstance(v, (int, float))
            and not isinstance(v, bool)
            and math.isfinite(float(v))
        )

    @staticmethod
    def _is_hex(v, n: int) -> bool:
        return (
            isinstance(v, str)
            and len(v) == n
            and all(c in "0123456789abcdef" for c in v)
        )

    @staticmethod
    def _is_nonempty_str(v) -> bool:
        return isinstance(v, str) and len(v) > 0

    def _exact_keys(self, obj, expected, path: str, errors: list[str]) -> bool:
        if not isinstance(obj, dict):
            errors.append(f"{path}: expected object, got {type(obj).__name__}")
            return False
        got = set(obj.keys())
        exp = set(expected)
        missing = sorted(exp - got)
        extra = sorted(got - exp)
        if missing:
            errors.append(f"{path}: missing keys {missing}")
        if extra:
            errors.append(f"{path}: unexpected keys {extra}")
        return not missing and not extra

    # -- receipt schema ----------------------------------------------------
    def validate_receipt(self, obj) -> ValidationResult:
        errors: list[str] = []
        if not self._exact_keys(obj, self.RECEIPT_TOP_KEYS, "receipt", errors):
            return ValidationResult(False, errors)

        if obj["schema_version"] != RECEIPT_SCHEMA_VERSION:
            errors.append(
                f"receipt.schema_version: expected {RECEIPT_SCHEMA_VERSION!r}"
            )
        if not self._is_hex(obj["receipt_id"], 64):
            errors.append("receipt.receipt_id: expected 64 lowercase hex chars")

        # payment ----------------------------------------------------------
        pay = obj["payment"]
        if self._exact_keys(pay, self.PAYMENT_KEYS, "receipt.payment", errors):
            if not self._is_nonempty_str(pay["payer"]):
                errors.append("receipt.payment.payer: expected non-empty string")
            if not (self._is_int(pay["amount_units"]) and pay["amount_units"] > 0):
                errors.append(
                    "receipt.payment.amount_units: expected positive integer"
                )
            if pay["currency"] != "MOCK":
                errors.append("receipt.payment.currency: expected 'MOCK'")
            if not self._is_hex(pay["tx_sig"], 64):
                errors.append("receipt.payment.tx_sig: expected 64 hex chars")

        # verification -----------------------------------------------------
        ver = obj["verification"]
        if self._exact_keys(ver, self.VERIFICATION_KEYS, "receipt.verification", errors):
            if not isinstance(ver["verified"], bool):
                errors.append("receipt.verification.verified: expected bool")
            if not self._is_nonempty_str(ver["verifier"]):
                errors.append("receipt.verification.verifier: expected non-empty string")
            if ver["method"] != "exact_label_check":
                errors.append(
                    "receipt.verification.method: expected 'exact_label_check'"
                )
            if not (self._is_int(ver["answer"]) and 0 <= ver["answer"] < CLASSES):
                errors.append(
                    f"receipt.verification.answer: expected int in [0,{CLASSES - 1}]"
                )
            if not (
                self._is_int(ver["checked_at_slot"]) and ver["checked_at_slot"] >= 0
            ):
                errors.append(
                    "receipt.verification.checked_at_slot: expected non-negative int"
                )
            if not self._is_hex(ver["reference_hash"], 64):
                errors.append(
                    "receipt.verification.reference_hash: expected 64 hex chars"
                )

        # slot + example ---------------------------------------------------
        slot = obj["slot"]
        if self._exact_keys(slot, self.SLOT_KEYS, "receipt.slot", errors):
            if slot["lane"] != LANE_ID:
                errors.append(f"receipt.slot.lane: expected {LANE_ID!r}")
            if not (self._is_int(slot["slot"]) and slot["slot"] >= 0):
                errors.append("receipt.slot.slot: expected non-negative int")
            ex = slot["example"]
            if self._exact_keys(ex, self.EXAMPLE_KEYS, "receipt.slot.example", errors):
                if not self._is_nonempty_str(ex["example_id"]):
                    errors.append(
                        "receipt.slot.example.example_id: expected non-empty string"
                    )
                if ex["domain"] not in ("A", "B"):
                    errors.append("receipt.slot.example.domain: expected 'A' or 'B'")
                if not isinstance(ex["permissioned"], bool):
                    errors.append("receipt.slot.example.permissioned: expected bool")
                feats = ex["features"]
                if not isinstance(feats, list) or len(feats) != DIM:
                    errors.append(
                        f"receipt.slot.example.features: expected list of {DIM} numbers"
                    )
                elif not all(self._is_num(x) for x in feats):
                    errors.append(
                        "receipt.slot.example.features: all values must be finite numbers"
                    )
                if not (self._is_int(ex["label"]) and 0 <= ex["label"] < CLASSES):
                    errors.append(
                        f"receipt.slot.example.label: expected int in [0,{CLASSES - 1}]"
                    )
                if not self._is_hex(ex["prompt_hash"], 64):
                    errors.append(
                        "receipt.slot.example.prompt_hash: expected 64 hex chars"
                    )

        return ValidationResult(len(errors) == 0, errors)

    # -- manifest schema ---------------------------------------------------
    def validate_manifest(self, obj) -> ValidationResult:
        errors: list[str] = []
        if not self._exact_keys(obj, self.MANIFEST_TOP_KEYS, "manifest", errors):
            return ValidationResult(False, errors)

        if obj["schema_version"] != MANIFEST_SCHEMA_VERSION:
            errors.append(
                f"manifest.schema_version: expected {MANIFEST_SCHEMA_VERSION!r}"
            )
        for key in ("manifest_id", "base_hash", "adapter_hash", "fingerprint_hash"):
            if not self._is_hex(obj[key], 64):
                errors.append(f"manifest.{key}: expected 64 lowercase hex chars")
        if not self._is_nonempty_str(obj["adapter_id"]):
            errors.append("manifest.adapter_id: expected non-empty string")
        if not (self._is_int(obj["example_count"]) and obj["example_count"] >= 0):
            errors.append("manifest.example_count: expected non-negative int")
        if not (self._is_int(obj["issued_at_slot"]) and obj["issued_at_slot"] >= 0):
            errors.append("manifest.issued_at_slot: expected non-negative int")
        if not (self._is_int(obj["version"]) and obj["version"] >= 1):
            errors.append("manifest.version: expected integer >= 1")

        tp = obj["trust_params"]
        if self._exact_keys(tp, self.TRUST_PARAM_KEYS, "manifest.trust_params", errors):
            if not (
                self._is_num(tp["ema_alpha"])
                and 0.0 < float(tp["ema_alpha"]) <= 1.0
            ):
                errors.append("manifest.trust_params.ema_alpha: expected (0, 1]")
            if not (
                self._is_num(tp["decay_per_epoch"])
                and 0.0 < float(tp["decay_per_epoch"]) <= 1.0
            ):
                errors.append("manifest.trust_params.decay_per_epoch: expected (0, 1]")
            if not (
                self._is_num(tp["bootstrap"])
                and 0.0 <= float(tp["bootstrap"]) <= 1.0
            ):
                errors.append("manifest.trust_params.bootstrap: expected [0, 1]")

        if not self._is_hex(obj["signer"], 64):
            errors.append("manifest.signer: expected 64 hex chars (ed25519 pubkey)")
        if not self._is_hex(obj["signature"], 128):
            errors.append("manifest.signature: expected 128 hex chars (ed25519 sig)")

        return ValidationResult(len(errors) == 0, errors)

    def validate_cairn(self, obj) -> ValidationResult:
        return ext.validate_cairn_exact(obj)

    def validate_f_manifest(self, obj) -> ValidationResult:
        return ext.validate_f_manifest_exact(obj)

    def validate(self, kind: str, obj) -> ValidationResult:
        if kind == "receipt":
            return self.validate_receipt(obj)
        if kind == "manifest":
            return self.validate_manifest(obj)
        if kind == "cairn":
            return self.validate_cairn(obj)
        if kind in ("f_manifest", "swarm_manifest"):
            return self.validate_f_manifest(obj)
        raise ValueError(f"unknown schema kind {kind!r}")


# ---------------------------------------------------------------------------
# Read-only Holosol-like lane mock
# ---------------------------------------------------------------------------
class LaneReadOnlyError(PermissionError):
    """Raised on any attempted mutation of the read-only lane mock."""


class ReadOnlyLaneMock:
    """Immutable, slot-indexed lane fixture (HoloSol-like read-only mock).

    Readers always receive deep copies, so no caller can mutate lane state even
    indirectly.  Every write-style method raises LaneReadOnlyError.
    """

    def __init__(self, lane_id: str, slots: dict[int, list[dict]]):
        if lane_id != LANE_ID:
            raise ValueError(f"unexpected lane_id {lane_id!r}")
        self.lane_id = lane_id
        self._slots: dict[int, list[dict]] = {}
        for k in sorted(slots.keys(), key=lambda x: int(x)):
            ik = int(k)
            self._slots[ik] = copy.deepcopy(list(slots[k]))
        self._slot_numbers = sorted(self._slots.keys())
        self._sealed = True

    @classmethod
    def from_fixture(cls, fixture: dict) -> "ReadOnlyLaneMock":
        slots: dict[int, list[dict]] = {}
        for k, v in fixture["slots"].items():
            slots[int(k)] = v
        return cls(fixture["lane_id"], slots)

    def latest_slot(self) -> int:
        return self._slot_numbers[-1]

    def slot_numbers(self) -> list[int]:
        return list(self._slot_numbers)

    def receipt_count(self) -> int:
        return sum(len(v) for v in self._slots.values())

    def get_slot(self, slot: int) -> list[dict]:
        key = int(slot)
        if key not in self._slots:
            raise KeyError(f"slot {key} not present in lane")
        return copy.deepcopy(self._slots[key])

    def iter_slots(self, start: int = 0, end: int | None = None):
        """Yield (slot, receipts) for start <= slot < end, in ascending order."""
        stop = self.latest_slot() + 1 if end is None else int(end)
        for s in self._slot_numbers:
            if int(start) <= s < stop:
                yield s, self.get_slot(s)

    def _deny(self, *args, **kwargs):
        raise LaneReadOnlyError(
            f"lane {self.lane_id!r} is read-only; write/inject operations are forbidden"
        )

    # Write-style API surface is deliberately present but always denied.
    append_receipt = _deny
    write_slot = _deny
    inject_receipt = _deny
    mutate = _deny
    delete_receipt = _deny
    set_slot = _deny


# ---------------------------------------------------------------------------
# Receipt verification (independent of the receipt's own verified flag)
# ---------------------------------------------------------------------------
@dataclass
class VerificationOutcome:
    ok: bool
    reason: str


def verify_receipt(receipt: dict) -> VerificationOutcome:
    """Independently check permission + verification truth.

    A receipt is trainable only when the example is permissioned AND the
    verifier's answer matches the example label AND the reference hash matches
    the canonical example hash AND the verifier reports verified=True.  A
    forged `verified=True` with a wrong answer is rejected on `answer_mismatch`.
    Payment is never consulted here.
    """
    ex = receipt["slot"]["example"]
    if not ex["permissioned"]:
        return VerificationOutcome(False, "not_permissioned")
    ver = receipt["verification"]
    expected_ref = example_reference_hash(ex)
    if ver["reference_hash"] != expected_ref:
        return VerificationOutcome(False, "reference_hash_mismatch")
    if not ver["verified"]:
        return VerificationOutcome(False, "verifier_reported_not_verified")
    if ver["answer"] != ex["label"]:
        return VerificationOutcome(False, "answer_mismatch")
    return VerificationOutcome(True, "verified")


# ---------------------------------------------------------------------------
# Fixture construction (deterministic synthetic numeric scenario)
# ---------------------------------------------------------------------------
def build_scenario(seed: int = SEED) -> dict:
    """Create the numeric scenario and the Holosol-like lane fixture.

    The RNG draw order is fixed and intentional: the base rule / general shift /
    domain residuals and feature means are drawn first, then the base corpus,
    then domain train/held-out features.  The lane receipts are built from
    those arrays, so replay and held-out evaluation read the lane itself.
    """
    rng = np.random.default_rng(seed)

    def randn(*shape, scale=1.0):
        return rng.normal(0, scale, size=shape)

    # Ground-truth rules ---------------------------------------------------
    W0 = randn(DIM, CLASSES, scale=0.8)
    U = randn(DIM, 2)
    V = randn(CLASSES, 2)
    dG = (U * np.array([2.6, 1.8])) @ V.T + randn(DIM, CLASSES, scale=0.15)
    dG *= GENERAL_SCALE
    dA = randn(DIM, CLASSES, scale=0.9) * RESIDUAL_SCALE
    dB = randn(DIM, CLASSES, scale=0.9) * RESIDUAL_SCALE
    W_A = W0 + dG + dA
    W_B = W0 + dG + dB

    mu = randn(DIM)
    mu = mu / np.linalg.norm(mu) * COMMON_MEAN_NORM
    mu_A = mu + randn(DIM) * 0.9
    mu_B = mu + randn(DIM) * 0.9

    # Base pretraining corpus (general rule only) --------------------------
    Xbase = rng.normal(0, 1.0, size=(N_BASE_CORPUS, DIM))
    ybase = (Xbase @ W0).argmax(axis=1)

    # General calibration stream: common-mean traffic with no domain offset.
    # Used to compute the general adapter's prototype for GenKnowSub.
    g_rng = np.random.default_rng(seed ^ 0x600D)
    Xgen_ref = g_rng.normal(0, 1.0, size=(2000, DIM)) + mu

    def sample(W, mean, n):
        X = rng.normal(0, 1.0, size=(n, DIM)) + mean
        y = (X @ W).argmax(axis=1)
        return X, y

    # Replayable training features + later held-out features ----------------
    XA, yA = sample(W_A, mu_A, N_TRAIN_PER_DOMAIN)
    XB, yB = sample(W_B, mu_B, N_TRAIN_PER_DOMAIN)
    XhA, yhA = sample(W_A, mu_A, N_HELDOUT_PER_DOMAIN)
    XhB, yhB = sample(W_B, mu_B, N_HELDOUT_PER_DOMAIN)

    # Separate RNG for excluded/noise receipts so the main scenario is intact
    noise_rng = np.random.default_rng(seed ^ 0x5EED)

    def make_example(split, domain, idx, features, label, permissioned):
        example_id = f"ex-{split}-{domain}-{idx:04d}"
        prompt_hash = sha256_hex(f"prompt|{LANE_ID}|{example_id}|{domain}".encode())
        return {
            "example_id": example_id,
            "domain": domain,
            "permissioned": bool(permissioned),
            "features": [float(x) for x in np.asarray(features, dtype=np.float64)],
            "label": int(label),
            "prompt_hash": prompt_hash,
        }

    def noise_example(split, domain, idx, permissioned):
        W = W_A if domain == "A" else W_B
        mean = mu_A if domain == "A" else mu_B
        X = noise_rng.normal(0, 1.0, size=(1, DIM)) + mean
        y = int((X @ W).argmax(axis=1)[0])
        return make_example(split, domain, idx, X[0], y, permissioned), y

    def make_receipt(
        slot_num,
        example,
        payment_units=10,
        verified=True,
        answer=None,
        tx_salt="",
    ):
        if answer is None:
            answer = int(example["label"])
        receipt_id = sha256_hex(
            f"receipt|{LANE_ID}|{slot_num}|{example['example_id']}|{tx_salt}".encode()
        )
        return {
            "schema_version": RECEIPT_SCHEMA_VERSION,
            "receipt_id": receipt_id,
            "payment": {
                "payer": "mock-payer-1",
                "amount_units": int(payment_units),
                "currency": "MOCK",
                "tx_sig": sha256_hex(
                    f"tx|{LANE_ID}|{slot_num}|{example['example_id']}|{tx_salt}".encode()
                ),
            },
            "verification": {
                "verified": bool(verified),
                "verifier": "reference-verifier-1",
                "method": "exact_label_check",
                "answer": int(answer),
                "checked_at_slot": int(slot_num),
                "reference_hash": example_reference_hash(example),
            },
            "slot": {
                "lane": LANE_ID,
                "slot": int(slot_num),
                "example": example,
            },
        }

    slots: dict[int, list[dict]] = {s: [] for s in range(TOTAL_SLOTS)}

    # Slots 0..11: 20 A + 20 B permissioned verified training receipts -------
    ai = 0
    bi = 0
    for s in range(TRAIN_SLOTS[0], TRAIN_SLOTS[1] + 1):
        for _ in range(RECEIPTS_PER_SLOT_PER_DOMAIN):
            ex = make_example("train", "A", ai, XA[ai], int(yA[ai]), True)
            slots[s].append(make_receipt(s, ex, payment_units=10))
            ai += 1
        for _ in range(RECEIPTS_PER_SLOT_PER_DOMAIN):
            ex = make_example("train", "B", bi, XB[bi], int(yB[bi]), True)
            slots[s].append(make_receipt(s, ex, payment_units=10))
            bi += 1

    # Excluded receipts interspersed in the training window ------------------
    # slot 3: verified but NOT permissioned -> excluded (consent)
    ex_np, y_np = noise_example("noise-unpermissioned", "A", 9000, permissioned=False)
    slots[3].append(
        make_receipt(3, ex_np, payment_units=10, verified=True, answer=y_np, tx_salt="perm")
    )
    # slot 5: permissioned but verifier reports not verified (wrong answer)
    ex_nv, y_nv = noise_example("noise-unverified", "B", 9001, permissioned=True)
    slots[5].append(
        make_receipt(
            5, ex_nv, payment_units=10, verified=False, answer=(y_nv + 1) % CLASSES,
            tx_salt="unverified",
        )
    )
    # slot 7: PAID-BUT-WRONG fixture receipt. Huge payment, permissioned,
    # claims verified=True (forged), but answer != label. Must be rejected.
    ex_pw, y_pw = noise_example("noise-paid-wrong", "B", 9002, permissioned=True)
    paid_wrong_fixture = make_receipt(
        7,
        ex_pw,
        payment_units=1_000_000,
        verified=True,
        answer=(y_pw + 1) % CLASSES,
        tx_salt="paid-wrong-fixture",
    )
    slots[7].append(paid_wrong_fixture)

    # Slots 12..17: later held-out slots (20 A + 20 B per slot) --------------
    hi_a = 0
    hi_b = 0
    for s in range(HELDOUT_SLOTS[0], HELDOUT_SLOTS[1] + 1):
        for _ in range(RECEIPTS_PER_SLOT_PER_DOMAIN):
            ex = make_example("held", "A", hi_a, XhA[hi_a], int(yhA[hi_a]), True)
            slots[s].append(make_receipt(s, ex, payment_units=1))
            hi_a += 1
        for _ in range(RECEIPTS_PER_SLOT_PER_DOMAIN):
            ex = make_example("held", "B", hi_b, XhB[hi_b], int(yhB[hi_b]), True)
            slots[s].append(make_receipt(s, ex, payment_units=1))
            hi_b += 1

    fixture = {
        "fixture_version": FIXTURE_VERSION,
        "lane_id": LANE_ID,
        "seed": seed,
        "train_slot_range": list(TRAIN_SLOTS),
        "heldout_slot_range": list(HELDOUT_SLOTS),
        "slots": {str(s): slots[s] for s in sorted(slots)},
    }

    return {
        "fixture": fixture,
        "W0": W0,
        "mu": mu,
        "mu_A": mu_A,
        "mu_B": mu_B,
        "Xgen_ref": Xgen_ref,
        "W_A": W_A,
        "W_B": W_B,
        "dG": dG,
        "dA": dA,
        "dB": dB,
        "Xbase": Xbase,
        "ybase": ybase,
        "XA": XA,
        "yA": yA,
        "XB": XB,
        "yB": yB,
        "XhA": XhA,
        "yhA": yhA,
        "XhB": XhB,
        "yhB": yhB,
        "paid_wrong_fixture": paid_wrong_fixture,
        "injected_example": make_example(
            "injected", "A", 9999, XhA[0], int(yhA[0]), True
        ),
        "injected_true_label": int(yhA[0]),
    }


# ---------------------------------------------------------------------------
# Trust ledger -- verification is the only trust input
# ---------------------------------------------------------------------------
class TrustLedger:
    """Trust EMA + decay where payment is explicitly NOT an input.

    `apply_verification` is the only mutator of trust.  `apply_payment` exists
    only to raise, documenting that paid volume can never raise trust.
    """

    def __init__(self, adapter_ids: list[str], params: dict):
        self.params = copy.deepcopy(params)
        self.adapter_ids = list(adapter_ids)
        self.trust: dict[str, float] = {
            a: float(params["bootstrap"]) for a in self.adapter_ids
        }
        self.last_epoch: dict[str, int] = {a: 0 for a in self.adapter_ids}
        self.events: list[dict] = []

    def decay_to(self, adapter_id: str, epoch: int) -> float:
        dt = max(0, int(epoch) - self.last_epoch[adapter_id])
        if dt > 0:
            self.trust[adapter_id] *= float(self.params["decay_per_epoch"]) ** dt
            self.last_epoch[adapter_id] = int(epoch)
        return self.trust[adapter_id]

    def apply_verification(
        self, adapter_id: str, verified_correct: bool, epoch: int, receipt_id: str
    ) -> float:
        if adapter_id not in self.trust:
            raise KeyError(f"unknown adapter {adapter_id!r}")
        self.decay_to(adapter_id, epoch)
        alpha = float(self.params["ema_alpha"])
        obs = 1.0 if verified_correct else 0.0
        before = self.trust[adapter_id]
        self.trust[adapter_id] = alpha * obs + (1.0 - alpha) * before
        self.events.append(
            {
                "adapter_id": adapter_id,
                "epoch": int(epoch),
                "verified_correct": bool(verified_correct),
                "observation": obs,
                "trust_before": before,
                "trust_after": self.trust[adapter_id],
                "receipt_id": receipt_id,
            }
        )
        return self.trust[adapter_id]

    def apply_payment(self, *args, **kwargs):
        raise NotImplementedError(
            "payment is a demand signal only and cannot modify the trust ledger"
        )

    def snapshot(self) -> dict[str, float]:
        return {a: float(self.trust[a]) for a in self.adapter_ids}


# ---------------------------------------------------------------------------
# Replay engine: strict schema -> independent verification -> training/trust
# ---------------------------------------------------------------------------
class ReplayEngine:
    def __init__(
        self,
        checker: ExactSchemaChecker,
        adapter_by_domain: dict[str, str],
        trust_ledger: TrustLedger | None,
    ):
        self.checker = checker
        self.adapter_by_domain = dict(adapter_by_domain)
        self.trust_ledger = trust_ledger
        self.accepted: list[dict] = []
        self.rejected: list[dict] = []
        self.training_ids: set[str] = set()
        self.payment_demand_units: int = 0

    def process(self, receipt: dict, trust_epoch: int = 0) -> dict:
        slot_num = (
            int(receipt["slot"]["slot"])
            if isinstance(receipt, dict)
            and isinstance(receipt.get("slot"), dict)
            and isinstance(receipt["slot"].get("slot"), int)
            else None
        )
        validation = self.checker.validate_receipt(receipt)
        if not validation.ok:
            rec = {
                "receipt_id": receipt.get("receipt_id") if isinstance(receipt, dict) else None,
                "slot": slot_num,
                "accepted": False,
                "reason": "schema_invalid",
                "errors": validation.errors,
            }
            self.rejected.append(rec)
            return rec

        outcome = verify_receipt(receipt)
        # Payment is always counted as demand signal, never as trust/training.
        self.payment_demand_units += int(receipt["payment"]["amount_units"])

        if not outcome.ok:
            rec = {
                "receipt_id": receipt["receipt_id"],
                "slot": slot_num,
                "accepted": False,
                "reason": outcome.reason,
                "payment_units": int(receipt["payment"]["amount_units"]),
            }
            self.rejected.append(rec)
            return rec

        self.accepted.append(copy.deepcopy(receipt))
        self.training_ids.add(receipt["receipt_id"])
        domain = receipt["slot"]["example"]["domain"]
        if self.trust_ledger is not None:
            adapter_id = self.adapter_by_domain[domain]
            self.trust_ledger.apply_verification(
                adapter_id,
                verified_correct=True,
                epoch=trust_epoch,
                receipt_id=receipt["receipt_id"],
            )
        return {
            "receipt_id": receipt["receipt_id"],
            "slot": slot_num,
            "accepted": True,
            "reason": "verified",
            "domain": domain,
        }


def replay_slots(
    lane: ReadOnlyLaneMock,
    engine: ReplayEngine,
    start_slot: int,
    end_slot: int,
    trust_epoch: int = 0,
) -> dict:
    """Replay lane slots in ascending slot order; return an auditable summary."""
    order: list[dict] = []
    slots_seen: list[int] = []
    for slot_num, receipts in lane.iter_slots(start=start_slot, end=end_slot):
        slots_seen.append(slot_num)
        for receipt in receipts:
            result = engine.process(receipt, trust_epoch=trust_epoch)
            order.append(
                {
                    "slot": slot_num,
                    "receipt_id": receipt.get("receipt_id"),
                    "accepted": bool(result["accepted"]),
                    "reason": result["reason"],
                }
            )
    accepted_slots = [item["slot"] for item in order if item["accepted"]]
    return {
        "slots_visited": slots_seen,
        "entries_processed": len(order),
        "accepted": len(engine.accepted),
        "rejected": len(engine.rejected),
        "accepted_slots_nondecreasing": all(
            accepted_slots[i] <= accepted_slots[i + 1]
            for i in range(len(accepted_slots) - 1)
        ),
        "accepted_order_hash": canonical_hash(
            [
                {"slot": r["slot"]["slot"], "receipt_id": r["receipt_id"]}
                for r in engine.accepted
            ]
        ),
        "accepted_slots": accepted_slots,
        "rejection_reasons": sorted({r["reason"] for r in engine.rejected}),
        "rejected_details": copy.deepcopy(engine.rejected),
    }


# ---------------------------------------------------------------------------
# Numeric model training / Arrow + GenKnowSub routing
# ---------------------------------------------------------------------------
def train_base_ridge(X: np.ndarray, y: np.ndarray, classes: int = CLASSES, lam: float = BASE_RIDGE_LAMBDA) -> np.ndarray:
    Y = np.eye(classes, dtype=np.float64)[y]
    A = X.T @ X + lam * np.eye(X.shape[1], dtype=np.float64)
    return np.linalg.solve(A, X.T @ Y)


def train_adapter(
    Wbase: np.ndarray,
    X: np.ndarray,
    y: np.ndarray,
    steps: int = ADAPTER_STEPS,
    lr: float = ADAPTER_LR,
    lam: float = ADAPTER_LAMBDA,
) -> np.ndarray:
    """Full-batch softmax-cross-entropy residual adapter fit on slot-ordered X."""
    dW = np.zeros_like(Wbase, dtype=np.float64)
    Y = np.eye(Wbase.shape[1], dtype=np.float64)[y]
    n = len(X)
    for _ in range(int(steps)):
        logits = X @ (Wbase + dW)
        logits -= logits.max(axis=1, keepdims=True)
        P = np.exp(logits)
        P /= P.sum(axis=1, keepdims=True)
        grad = X.T @ (P - Y) / n + lam * dW
        dW -= lr * grad
    return dW


def extra_gradient_step(
    Wbase: np.ndarray,
    dW: np.ndarray,
    X: np.ndarray,
    y: np.ndarray,
    lr: float = 0.05,
    lam: float = ADAPTER_LAMBDA,
) -> np.ndarray:
    Y = np.eye(Wbase.shape[1], dtype=np.float64)[y]
    logits = X @ (Wbase + dW)
    logits -= logits.max(axis=1, keepdims=True)
    P = np.exp(logits)
    P /= P.sum(axis=1, keepdims=True)
    grad = X.T @ (P - Y) / len(X) + lam * dW
    return dW - lr * grad


def unit(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    return v / n if n > 0 else np.zeros_like(v)


def accuracy(W: np.ndarray, X: np.ndarray, y: np.ndarray) -> float:
    if len(X) == 0:
        return 0.0
    return float(((X @ W).argmax(axis=1) == y).mean())


class ArrowRouter:
    """Arrow-style |x.v| top-k softmax routing over adapter prototypes.

    Prototypes are unit-normalised mean input activations of each adapter's
    verified training examples.  For GenKnowSub the general adapter's prototype
    is subtracted from every adapter prototype and re-normalised before routing.
    """

    def __init__(self, prototypes: list[np.ndarray], top_k: int = ROUTING_TOP_K, tau: float = ROUTING_TAU):
        self.prototypes = [unit(np.asarray(p, dtype=np.float64)) for p in prototypes]
        self.top_k = int(top_k)
        self.tau = float(tau)

    def route(self, x: np.ndarray, eligible: list[bool] | None = None):
        n = len(self.prototypes)
        elig = [True] * n if eligible is None else [bool(e) for e in eligible]
        xn = unit(np.asarray(x, dtype=np.float64))
        scores = np.array([abs(float(xn @ v)) for v in self.prototypes], dtype=np.float64)
        candidates = [i for i in range(n) if elig[i]]
        weights = np.zeros(n, dtype=np.float64)
        if not candidates:
            return weights, scores, []
        candidates.sort(key=lambda i: (-scores[i], i))
        selected = candidates[: min(self.top_k, len(candidates))]
        sel_scores = scores[selected]
        shifted = (sel_scores - float(sel_scores.max())) / self.tau
        exps = np.exp(shifted)
        probs = exps / exps.sum()
        for i, p in zip(selected, probs):
            weights[i] = float(p)
        return weights, scores, selected


def evaluate_numeric(
    mode: str,
    examples: list[dict],
    Wbase: np.ndarray,
    delta_weights: list[np.ndarray] | None,
    router: ArrowRouter | None,
    general_delta: np.ndarray | None = None,
    eligible: list[bool] | None = None,
) -> dict:
    """Evaluate base / arrow / arrow_gks on held-out examples read from lane."""
    domains = []
    preds = []
    confidences = []
    top1_hits = []
    selected_counts = []
    domain_correct = {"A": 0, "B": 0}
    domain_total = {"A": 0, "B": 0}
    domain_index = {"A": 0, "B": 1}

    for ex in examples:
        x = np.asarray(ex["features"], dtype=np.float64)
        y = int(ex["label"])
        domain = ex["domain"]
        domains.append(domain)
        domain_total[domain] += 1

        if mode == "base":
            logits = x @ Wbase
            weights = None
            selected = []
        else:
            assert router is not None and delta_weights is not None
            weights, _scores, selected = router.route(x, eligible=eligible)
            logits = x @ Wbase
            if mode == "arrow":
                for i, w in enumerate(weights):
                    if w != 0.0:
                        logits = logits + w * (x @ delta_weights[i])
            elif mode == "arrow_gks":
                assert general_delta is not None
                logits = logits + (x @ general_delta)
                for i, w in enumerate(weights):
                    if w != 0.0:
                        logits = logits + w * (x @ (delta_weights[i] - general_delta))
            else:
                raise ValueError(f"unknown mode {mode!r}")

        pred = int(np.argmax(logits))
        preds.append(pred)
        if pred == y:
            domain_correct[domain] += 1
        if weights is not None:
            confidences.append(float(weights.max()))
            chosen = int(np.argmax(weights))
            top1_hits.append(chosen == domain_index[domain])
            selected_counts.append(int(np.count_nonzero(weights)))
        else:
            selected_counts.append(0)

    total = len(examples)
    correct = int(sum(1 for p, ex in zip(preds, examples) if p == int(ex["label"])))
    adaptive_apps = float(np.mean(selected_counts)) if total else 0.0
    # Cost model: base uses 0 adapter deltas; Arrow applies its top-k selected
    # adapters; Arrow+GenKnowSub applies selected residual deltas plus the one
    # shared general adapter per query.
    if mode == "base":
        adapter_applications = 0.0
    elif mode == "arrow":
        adapter_applications = adaptive_apps
    else:
        adapter_applications = adaptive_apps + 1.0
    delta_elements_per_query = adapter_applications * DIM * CLASSES

    return {
        "mode": mode,
        "accuracy": float(correct / total) if total else 0.0,
        "correct": correct,
        "total": total,
        "per_domain_accuracy": {
            d: (float(domain_correct[d] / domain_total[d]) if domain_total[d] else 0.0)
            for d in ("A", "B")
        },
        "mean_routing_confidence": (
            float(np.mean(confidences)) if confidences else None
        ),
        "top1_routing_accuracy": (
            float(np.mean(top1_hits)) if top1_hits else None
        ),
        "adapter_applications_per_query": float(adapter_applications),
        "delta_elements_per_query": float(delta_elements_per_query),
        "eligible_adapters": (
            [bool(e) for e in eligible]
            if eligible is not None
            else [True, True] if mode != "base" else []
        ),
    }


# ---------------------------------------------------------------------------
# Signed manifests + mock finality + in-flight pinning
# ---------------------------------------------------------------------------
class ManifestSigner:
    def __init__(self, seed_label: str = "holoio-swarm-first-test-signer-v1"):
        seed = hashlib.sha256(seed_label.encode("utf-8")).digest()
        self._sk = Ed25519PrivateKey.from_private_bytes(seed)
        self._pk = self._sk.public_key()
        self.public_hex = self._pk.public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        ).hex()

    def sign(self, body: dict) -> dict:
        manifest = copy.deepcopy(body)
        manifest.pop("signature", None)
        manifest["signer"] = self.public_hex
        payload = canonical_json(
            {k: v for k, v in manifest.items() if k != "signature"}
        ).encode("utf-8")
        manifest["signature"] = self._sk.sign(payload).hex()
        return manifest


def verify_manifest_signature(manifest: dict) -> tuple[bool, str]:
    try:
        pk_bytes = bytes.fromhex(manifest["signer"])
        sig_bytes = bytes.fromhex(manifest["signature"])
        pk = Ed25519PublicKey.from_public_bytes(pk_bytes)
        payload = canonical_json(
            {k: v for k, v in manifest.items() if k != "signature"}
        ).encode("utf-8")
        pk.verify(sig_bytes, payload)
        return True, "ok"
    except InvalidSignature:
        return False, "invalid_signature"
    except Exception as exc:  # noqa: BLE001 - malformed field should fail closed
        return False, f"{type(exc).__name__}: {exc}"


def build_manifest_body(
    adapter_id: str,
    base_hash: str,
    adapter_hash: str,
    fingerprint_hash: str,
    example_count: int,
    issued_at_slot: int,
    version: int,
    trust_params: dict,
) -> dict:
    return {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "manifest_id": sha256_hex(
            f"manifest|{adapter_id}|v{version}|{adapter_hash}|{issued_at_slot}".encode()
        ),
        "adapter_id": adapter_id,
        "base_hash": base_hash,
        "adapter_hash": adapter_hash,
        "fingerprint_hash": fingerprint_hash,
        "example_count": int(example_count),
        "issued_at_slot": int(issued_at_slot),
        "version": int(version),
        "trust_params": copy.deepcopy(trust_params),
    }


class ManifestSchemaError(Exception):
    pass


class ManifestSignatureError(Exception):
    pass


class BaseHashError(Exception):
    pass


class NotFinalizedError(Exception):
    pass


class ManifestVersionError(Exception):
    pass


class MockFinality:
    """Mock finalized-slot interface for the read-only lane chain."""

    def __init__(self, finalized_slot: int):
        self.finalized_slot = int(finalized_slot)

    def is_finalized(self, slot: int) -> bool:
        return int(slot) <= self.finalized_slot

    def advance_to(self, slot: int) -> int:
        if int(slot) < self.finalized_slot:
            raise ValueError("finalized slot cannot move backwards")
        self.finalized_slot = int(slot)
        return self.finalized_slot


@dataclass
class PinnedRequest:
    request_id: str
    manifest: dict
    manifest_hash: str


class ManifestRegistry:
    """Signed-manifest activation at finalized slots with in-flight pinning."""

    def __init__(
        self,
        expected_base_hash: str,
        trusted_signers: set[str],
        finality: MockFinality,
        checker: ExactSchemaChecker,
        adapter_id: str,
    ):
        self.expected_base_hash = expected_base_hash
        self.trusted_signers = set(trusted_signers)
        self.finality = finality
        self.checker = checker
        self.adapter_id = adapter_id
        self.active: dict | None = None
        self.history: list[dict] = []

    def _validate(self, manifest: dict, at_slot: int) -> None:
        validation = self.checker.validate_manifest(manifest)
        if not validation.ok:
            raise ManifestSchemaError("; ".join(validation.errors))
        ok, reason = verify_manifest_signature(manifest)
        if not ok:
            raise ManifestSignatureError(reason)
        if manifest["signer"] not in self.trusted_signers:
            raise ManifestSignatureError("untrusted signer")
        if manifest["adapter_id"] != self.adapter_id:
            raise ManifestVersionError(
                f"adapter_id mismatch: {manifest['adapter_id']!r} != {self.adapter_id!r}"
            )
        if manifest["base_hash"] != self.expected_base_hash:
            raise BaseHashError("manifest base_hash does not match local base")
        if manifest["issued_at_slot"] > int(at_slot):
            raise ManifestVersionError("manifest issued_at_slot is after activation slot")
        if not self.finality.is_finalized(at_slot):
            raise NotFinalizedError(
                f"slot {at_slot} is not finalized (finalized={self.finality.finalized_slot})"
            )
        if self.active is None:
            if manifest["version"] != 1:
                raise ManifestVersionError("first manifest must have version 1")
        else:
            if manifest["version"] != self.active["version"] + 1:
                raise ManifestVersionError(
                    f"expected version {self.active['version'] + 1}, got {manifest['version']}"
                )

    def promote(self, manifest: dict, at_slot: int) -> dict:
        self._validate(manifest, at_slot)
        self.active = copy.deepcopy(manifest)
        event = {
            "action": "activate" if len(self.history) == 0 else "promote",
            "at_slot": int(at_slot),
            "finalized_slot": self.finality.finalized_slot,
            "version": manifest["version"],
            "adapter_hash": manifest["adapter_hash"],
            "base_hash": manifest["base_hash"],
            "manifest_id": manifest["manifest_id"],
            "manifest_hash": canonical_hash(manifest),
        }
        self.history.append(event)
        return dict(event)

    def version_at(self, slot: int) -> int | None:
        """Manifest version that was active at a (finalized) slot."""
        chosen = None
        for ev in self.history:
            if ev["at_slot"] <= int(slot):
                chosen = ev["version"]
        return chosen

    def begin_request(self, request_id: str) -> PinnedRequest:
        if self.active is None:
            raise ManifestVersionError("no active manifest")
        pinned = copy.deepcopy(self.active)
        return PinnedRequest(
            request_id=request_id,
            manifest=pinned,
            manifest_hash=canonical_hash(pinned),
        )

    def complete_request(self, request: PinnedRequest) -> dict:
        pinned = request.manifest
        return {
            "request_id": request.request_id,
            "pinned_manifest_version": int(pinned["version"]),
            "pinned_manifest_id": pinned["manifest_id"],
            "pinned_manifest_hash": request.manifest_hash,
            "pinned_adapter_hash": pinned["adapter_hash"],
            "pinned_base_hash": pinned["base_hash"],
            "active_version_at_completion": (
                int(self.active["version"]) if self.active is not None else None
            ),
            "active_manifest_hash_at_completion": (
                canonical_hash(self.active) if self.active is not None else None
            ),
        }


# ---------------------------------------------------------------------------
# Main end-to-end harness
# ---------------------------------------------------------------------------
class FirstTestFailure(AssertionError):
    pass


def _require(cond: bool, message: str) -> None:
    if not cond:
        raise FirstTestFailure(message)


def run_first_test(out_path: str | pathlib.Path | None = None) -> dict:
    t0 = time.time()
    checker = ExactSchemaChecker()
    scenario = build_scenario(SEED)
    fixture = scenario["fixture"]
    lane = ReadOnlyLaneMock.from_fixture(fixture)

    details: dict = {}
    checks: dict[str, bool] = {}

    # ------------------------------------------------------------------
    # 1) Read-only lane mock + exact schema checker
    # ------------------------------------------------------------------
    lane_write_errors = {}
    attempted_writes = [
        ("append_receipt", lambda: lane.append_receipt(0, {"bad": True})),
        ("write_slot", lambda: lane.write_slot(0, [])),
        ("inject_receipt", lambda: lane.inject_receipt(0, {"bad": True})),
        ("mutate", lambda: lane.mutate(0, "no")),
        ("delete_receipt", lambda: lane.delete_receipt(0, 0)),
        ("set_slot", lambda: lane.set_slot(0, [])),
    ]
    for name, fn in attempted_writes:
        try:
            fn()
            lane_write_errors[name] = False
        except LaneReadOnlyError:
            lane_write_errors[name] = True
    lane_read_ok = True
    read_slot = lane.get_slot(0)
    if not read_slot:
        lane_read_ok = False
    # Mutating a returned copy must not mutate the lane.
    if read_slot:
        read_slot[0]["payment"]["amount_units"] = 999999999
    lane_state_unchanged = lane.get_slot(0)[0]["payment"]["amount_units"] != 999999999
    checks["lane_mock_read_only"] = bool(
        all(lane_write_errors.values()) and lane_read_ok and lane_state_unchanged
    )
    details["lane_mock"] = {
        "lane_id": lane.lane_id,
        "latest_slot": lane.latest_slot(),
        "slot_numbers": lane.slot_numbers(),
        "receipt_count": lane.receipt_count(),
        "write_attempts_blocked": lane_write_errors,
        "read_returns_isolated_copy": lane_state_unchanged,
    }

    # Exact schema checker: all fixture receipts must be schema-valid; negative
    # mutations must be rejected.  The paid-but-wrong fixture is structurally
    # VALID (its rejection is semantic verification, not schema).
    all_receipts = []
    for slot_num, receipts in lane.iter_slots():
        for r in receipts:
            all_receipts.append(r)
    schema_results = [checker.validate_receipt(r) for r in all_receipts]
    all_fixture_schema_ok = all(v.ok for v in schema_results)
    first_invalid = next(
        (v.errors for v in schema_results if not v.ok), None
    )

    sample_receipt = lane.get_slot(0)[0]
    tamper_cases = {}
    r_extra = copy.deepcopy(sample_receipt); r_extra["extra"] = 1
    tamper_cases["extra_top_level_key"] = not checker.validate_receipt(r_extra).ok
    r_missing = copy.deepcopy(sample_receipt); r_missing["payment"].pop("tx_sig")
    tamper_cases["missing_nested_key"] = not checker.validate_receipt(r_missing).ok
    r_neg = copy.deepcopy(sample_receipt); r_neg["payment"]["amount_units"] = -1
    tamper_cases["negative_payment"] = not checker.validate_receipt(r_neg).ok
    r_bool = copy.deepcopy(sample_receipt); r_bool["slot"]["slot"] = True
    tamper_cases["bool_for_int_slot"] = not checker.validate_receipt(r_bool).ok
    r_dim = copy.deepcopy(sample_receipt); r_dim["slot"]["example"]["features"] = r_dim["slot"]["example"]["features"][:-1]
    tamper_cases["wrong_feature_dim"] = not checker.validate_receipt(r_dim).ok
    r_nan = copy.deepcopy(sample_receipt); r_nan["slot"]["example"]["features"][0] = float("nan")
    tamper_cases["nan_feature"] = not checker.validate_receipt(r_nan).ok
    r_ver = copy.deepcopy(sample_receipt); r_ver["schema_version"] = "wrong-v9"
    tamper_cases["wrong_version"] = not checker.validate_receipt(r_ver).ok
    r_hex = copy.deepcopy(sample_receipt); r_hex["receipt_id"] = "ZZ" * 32
    tamper_cases["bad_hex_id"] = not checker.validate_receipt(r_hex).ok
    r_sig = copy.deepcopy(sample_receipt); r_sig["verification"]["method"] = "self_attested"
    tamper_cases["wrong_verification_method"] = not checker.validate_receipt(r_sig).ok

    h1 = canonical_hash(sample_receipt)
    h2 = canonical_hash(copy.deepcopy(sample_receipt))
    mutation_changes_hash = h1 != canonical_hash(r_neg)
    checks["exact_schema_checker"] = bool(
        all_fixture_schema_ok
        and all(tamper_cases.values())
        and h1 == h2
        and mutation_changes_hash
    )
    details["schema_checker"] = {
        "schema_versions": {
            "receipt": RECEIPT_SCHEMA_VERSION,
            "manifest": MANIFEST_SCHEMA_VERSION,
        },
        "fixture_receipts_checked": len(all_receipts),
        "fixture_receipts_all_valid": all_fixture_schema_ok,
        "first_invalid": first_invalid,
        "negative_tamper_cases_rejected": tamper_cases,
        "canonical_hash_deterministic": h1 == h2,
        "canonical_hash_changes_on_mutation": mutation_changes_hash,
        "sample_receipt_canonical_hash": h1,
    }

    # ------------------------------------------------------------------
    # 2) Replay permissioned verified examples in slot order
    # ------------------------------------------------------------------
    adapter_by_domain = {"A": "expert-A", "B": "expert-B"}
    trust_ledger = TrustLedger(["expert-A", "expert-B"], TRUST_PARAMS)
    engine = ReplayEngine(checker, adapter_by_domain, trust_ledger)
    replay_summary = replay_slots(
        lane, engine, start_slot=TRAIN_SLOTS[0], end_slot=TRAIN_SLOT_END, trust_epoch=0
    )
    accepted = engine.accepted
    accepted_A = [r for r in accepted if r["slot"]["example"]["domain"] == "A"]
    accepted_B = [r for r in accepted if r["slot"]["example"]["domain"] == "B"]

    # Rebuild ordered matrices from accepted lane receipts (slot order).
    def stack_examples(receipts):
        X = np.array(
            [r["slot"]["example"]["features"] for r in receipts], dtype=np.float64
        )
        y = np.array([r["slot"]["example"]["label"] for r in receipts], dtype=np.int64)
        ids = [r["receipt_id"] for r in receipts]
        return X, y, ids

    XA_replay, yA_replay, ids_A = stack_examples(accepted_A)
    XB_replay, yB_replay, ids_B = stack_examples(accepted_B)
    Xpool = np.vstack([XA_replay, XB_replay])
    ypool = np.concatenate([yA_replay, yB_replay])

    expected_fixture_rejects = {
        "not_permissioned",
        "verifier_reported_not_verified",
        "answer_mismatch",
    }
    fixture_reject_reasons = {r["reason"] for r in engine.rejected}
    paid_wrong_fixture_id = scenario["paid_wrong_fixture"]["receipt_id"]
    paid_wrong_fixture_rejected = paid_wrong_fixture_id not in engine.training_ids and any(
        r["receipt_id"] == paid_wrong_fixture_id and not r["accepted"]
        for r in engine.rejected
    )

    replay_ok = bool(
        len(accepted) == 2 * N_TRAIN_PER_DOMAIN
        and len(accepted_A) == N_TRAIN_PER_DOMAIN
        and len(accepted_B) == N_TRAIN_PER_DOMAIN
        and replay_summary["accepted_slots_nondecreasing"]
        and replay_summary["rejected"] == 3
        and fixture_reject_reasons == expected_fixture_rejects
        and paid_wrong_fixture_rejected
        and len(engine.training_ids) == len(accepted)
        and all(
            r["slot"]["example"]["permissioned"] and r["verification"]["reference_hash"]
            for r in accepted
        )
    )
    checks["slot_order_replay"] = replay_ok
    details["replay"] = {
        "train_slot_range": list(TRAIN_SLOTS),
        "slots_visited": replay_summary["slots_visited"],
        "entries_processed": replay_summary["entries_processed"],
        "accepted": replay_summary["accepted"],
        "accepted_A": len(accepted_A),
        "accepted_B": len(accepted_B),
        "rejected": replay_summary["rejected"],
        "rejection_reasons": replay_summary["rejection_reasons"],
        "rejected_details": replay_summary["rejected_details"],
        "accepted_slots_nondecreasing": replay_summary["accepted_slots_nondecreasing"],
        "accepted_order_hash": replay_summary["accepted_order_hash"],
        "training_set_size": len(engine.training_ids),
        "paid_wrong_fixture_receipt_id": paid_wrong_fixture_id,
        "paid_wrong_fixture_rejected": paid_wrong_fixture_rejected,
        "trust_after_replay": trust_ledger.snapshot(),
        "trust_events_after_replay": len(trust_ledger.events),
        "payment_demand_units_observed": engine.payment_demand_units,
    }

    # ------------------------------------------------------------------
    # 3) Train base + two same-base adapters + general adapter, evaluate
    # ------------------------------------------------------------------
    Xbase, ybase = scenario["Xbase"], scenario["ybase"]
    Wbase = train_base_ridge(Xbase, ybase)
    base_hash = weights_hash(Wbase)

    dW_A = train_adapter(Wbase, XA_replay, yA_replay)
    dW_B = train_adapter(Wbase, XB_replay, yB_replay)
    dW_G = train_adapter(Wbase, Xpool, ypool)
    adapter_hash_A = weights_hash(dW_A)
    adapter_hash_B = weights_hash(dW_B)

    # Prototypes (raw and GenKnowSub-subtracted) from slot-ordered replay data.
    # The general prototype comes from the general adapter's calibration stream
    # (common-mean inputs with no domain offset).  GenKnowSub subtracts that
    # general direction from each adapter prototype, projects out any residual
    # component along it (so the huge shared feature mean cannot leak into the
    # |x.v| gate), and re-normalises.
    vA_raw = unit(XA_replay.mean(axis=0))
    vB_raw = unit(XB_replay.mean(axis=0))
    vG = unit(scenario["Xgen_ref"].mean(axis=0))

    def genknowsub_prototype(v_raw: np.ndarray, v_general: np.ndarray) -> np.ndarray:
        r = v_raw - v_general
        r = r - float(r @ v_general) * v_general
        return unit(r)

    vA_res = genknowsub_prototype(vA_raw, vG)
    vB_res = genknowsub_prototype(vB_raw, vG)

    # Held-out later slots read from the lane (never replayed into training)
    heldout_examples = []
    heldout_ids = []
    heldout_schema_ok = True
    heldout_verified_ok = True
    for slot_num, receipts in lane.iter_slots(
        start=HELDOUT_SLOTS[0], end=HELDOUT_SLOTS[1] + 1
    ):
        for r in receipts:
            if not checker.validate_receipt(r).ok:
                heldout_schema_ok = False
                continue
            if not verify_receipt(r).ok:
                heldout_verified_ok = False
                continue
            heldout_examples.append(
                {
                    "features": r["slot"]["example"]["features"],
                    "label": r["slot"]["example"]["label"],
                    "domain": r["slot"]["example"]["domain"],
                    "example_id": r["slot"]["example"]["example_id"],
                    "receipt_id": r["receipt_id"],
                }
            )
            heldout_ids.append(r["receipt_id"])
    heldout_disjoint = len(set(heldout_ids) & engine.training_ids) == 0

    router_arrow = ArrowRouter([vA_raw, vB_raw], top_k=ROUTING_TOP_K, tau=ROUTING_TAU)
    router_gks = ArrowRouter([vA_res, vB_res], top_k=ROUTING_TOP_K, tau=ROUTING_TAU)

    metrics_base = evaluate_numeric("base", heldout_examples, Wbase, None, None)
    metrics_arrow = evaluate_numeric(
        "arrow", heldout_examples, Wbase, [dW_A, dW_B], router_arrow
    )
    metrics_gks = evaluate_numeric(
        "arrow_gks",
        heldout_examples,
        Wbase,
        [dW_A, dW_B],
        router_gks,
        general_delta=dW_G,
    )

    # Gating ablation: adapter B gated off (not eligible) for Arrow routing
    metrics_arrow_gated = evaluate_numeric(
        "arrow",
        heldout_examples,
        Wbase,
        [dW_A, dW_B],
        router_arrow,
        eligible=[True, False],
    )

    # Sensitivity table over routing temperature (reported for honesty)
    tau_sensitivity = {}
    for tau in (0.02, 0.05, 0.1, 0.2):
        r_a = ArrowRouter([vA_raw, vB_raw], top_k=ROUTING_TOP_K, tau=tau)
        r_g = ArrowRouter([vA_res, vB_res], top_k=ROUTING_TOP_K, tau=tau)
        m_a = evaluate_numeric("arrow", heldout_examples, Wbase, [dW_A, dW_B], r_a)
        m_g = evaluate_numeric(
            "arrow_gks",
            heldout_examples,
            Wbase,
            [dW_A, dW_B],
            r_g,
            general_delta=dW_G,
        )
        tau_sensitivity[f"{tau:.2f}"] = {
            "arrow_accuracy": m_a["accuracy"],
            "arrow_gks_accuracy": m_g["accuracy"],
            "arrow_confidence": m_a["mean_routing_confidence"],
            "arrow_gks_confidence": m_g["mean_routing_confidence"],
        }

    # Add deltas to metric dicts
    metrics_arrow["accuracy_delta_vs_base"] = (
        metrics_arrow["accuracy"] - metrics_base["accuracy"]
    )
    metrics_gks["accuracy_delta_vs_base"] = (
        metrics_gks["accuracy"] - metrics_base["accuracy"]
    )
    metrics_gks["accuracy_delta_vs_arrow"] = (
        metrics_gks["accuracy"] - metrics_arrow["accuracy"]
    )
    metrics_arrow_gated["accuracy_delta_vs_full_arrow"] = (
        metrics_arrow_gated["accuracy"] - metrics_arrow["accuracy"]
    )

    gating_weight_on_disabled = 0.0
    for ex in heldout_examples:
        w, _s, _sel = router_arrow.route(
            np.asarray(ex["features"], dtype=np.float64), eligible=[True, False]
        )
        gating_weight_on_disabled += float(w[1])
    gating_excluded = gating_weight_on_disabled == 0.0

    # Checks for the numeric demo (actual measured numbers, no hard-coded metrics)
    numeric_ok = bool(
        heldout_schema_ok
        and heldout_verified_ok
        and heldout_disjoint
        and len(heldout_examples) == 2 * N_HELDOUT_PER_DOMAIN
        and metrics_base["accuracy"] < metrics_arrow["accuracy"]
        and metrics_arrow["accuracy"] < metrics_gks["accuracy"]
        and metrics_gks["accuracy"] >= 0.85
        and metrics_base["accuracy"] < 0.25
        and gating_excluded
        and metrics_arrow_gated["accuracy"] < metrics_arrow["accuracy"]
    )
    checks["heldout_numeric_demo"] = numeric_ok
    checks["gating_ablation_excludes_unverified"] = bool(gating_excluded)
    details["numeric_demo"] = {
        "seed": SEED,
        "dim": DIM,
        "classes": CLASSES,
        "heldout_slots": list(HELDOUT_SLOTS),
        "heldout_example_count": len(heldout_examples),
        "heldout_schema_ok": heldout_schema_ok,
        "heldout_verified_ok": heldout_verified_ok,
        "heldout_ids_disjoint_from_training": heldout_disjoint,
        "training_feature_hash_A": canonical_hash(
            {"shape": list(XA_replay.shape), "hash": sha256_hex(np.ascontiguousarray(XA_replay, dtype=np.float64).tobytes())}
        ),
        "training_feature_hash_B": canonical_hash(
            {"shape": list(XB_replay.shape), "hash": sha256_hex(np.ascontiguousarray(XB_replay, dtype=np.float64).tobytes())}
        ),
        "hyperparameters": {
            "residual_scale": RESIDUAL_SCALE,
            "general_scale": GENERAL_SCALE,
            "common_mean_norm": COMMON_MEAN_NORM,
            "base_ridge_lambda": BASE_RIDGE_LAMBDA,
            "adapter_steps": ADAPTER_STEPS,
            "adapter_lr": ADAPTER_LR,
            "adapter_lambda": ADAPTER_LAMBDA,
            "routing_top_k": ROUTING_TOP_K,
            "routing_tau": ROUTING_TAU,
        },
        "prototype_cosines": {
            "raw_A_dot_raw_B": float(vA_raw @ vB_raw),
            "residual_A_dot_residual_B": float(vA_res @ vB_res),
            "raw_A_dot_general": float(vA_raw @ vG),
            "raw_B_dot_general": float(vB_raw @ vG),
            "general_calibration_size": int(scenario["Xgen_ref"].shape[0]),
        },
        "base_training_accuracy_on_base_corpus": accuracy(Wbase, Xbase, ybase),
        "training_accuracy_on_replayed_A": accuracy(Wbase + dW_A, XA_replay, yA_replay),
        "training_accuracy_on_replayed_B": accuracy(Wbase + dW_B, XB_replay, yB_replay),
        "measured_metrics": {
            "base": metrics_base,
            "arrow": metrics_arrow,
            "arrow_gks": metrics_gks,
            "arrow_gated_no_B": metrics_arrow_gated,
        },
        "gating_ablation": {
            "disabled_adapter": "expert-B",
            "sum_weight_on_disabled_adapter": gating_weight_on_disabled,
            "disabled_weight_always_zero": gating_excluded,
            "accuracy_full_arrow": metrics_arrow["accuracy"],
            "accuracy_gated_arrow": metrics_arrow_gated["accuracy"],
            "adapter_applications_full_arrow": metrics_arrow["adapter_applications_per_query"],
            "adapter_applications_gated_arrow": metrics_arrow_gated["adapter_applications_per_query"],
        },
        "routing_temperature_sensitivity": tau_sensitivity,
        "general_adapter_hash": weights_hash(dW_G),
    }

    # ------------------------------------------------------------------
    # 4) Inject one paid-but-wrong receipt
    # ------------------------------------------------------------------
    # Build a schema-valid, permissioned, paid-but-wrong receipt using a fresh
    # example id.  It claims verified=True but its answer is wrong by 1 class.
    inj_ex = scenario["injected_example"]
    inj_true_label = scenario["injected_true_label"]
    inj_wrong_answer = (inj_true_label + 1) % CLASSES
    injected_paid_wrong = {
        "schema_version": RECEIPT_SCHEMA_VERSION,
        "receipt_id": sha256_hex(b"injected-paid-but-wrong-receipt-v1"),
        "payment": {
            "payer": "attacker-payer-1",
            "amount_units": 1_000_000,
            "currency": "MOCK",
            "tx_sig": sha256_hex(b"injected-paid-but-wrong-tx-v1"),
        },
        "verification": {
            "verified": True,  # forged claim; independent check catches wrong answer
            "verifier": "claimed-verifier-x",
            "method": "exact_label_check",
            "answer": inj_wrong_answer,
            "checked_at_slot": TRAIN_SLOT_END - 1,
            "reference_hash": example_reference_hash(inj_ex),
        },
        "slot": {
            "lane": LANE_ID,
            "slot": TRAIN_SLOT_END - 1,
            "example": copy.deepcopy(inj_ex),
        },
    }
    injected_schema_valid = checker.validate_receipt(injected_paid_wrong).ok

    # Attempt to inject into the read-only lane: must be blocked.
    lane_injection_blocked = False
    try:
        lane.inject_receipt(TRAIN_SLOT_END - 1, injected_paid_wrong)
    except LaneReadOnlyError:
        lane_injection_blocked = True

    # Process through the replay/admission engine and prove no state changed.
    training_size_before = len(engine.training_ids)
    accepted_before = len(engine.accepted)
    trust_before_injection = trust_ledger.snapshot()
    events_before_injection = len(trust_ledger.events)
    adapter_hashes_before = {
        "expert-A": weights_hash(dW_A),
        "expert-B": weights_hash(dW_B),
        "general": weights_hash(dW_G),
    }
    injection_result = engine.process(injected_paid_wrong, trust_epoch=1)
    training_size_after = len(engine.training_ids)
    accepted_after = len(engine.accepted)
    trust_after_injection = trust_ledger.snapshot()
    events_after_injection = len(trust_ledger.events)
    adapter_hashes_after = {
        "expert-A": weights_hash(dW_A),
        "expert-B": weights_hash(dW_B),
        "general": weights_hash(dW_G),
    }
    injected_id = injected_paid_wrong["receipt_id"]
    injected_not_in_training = injected_id not in engine.training_ids
    trust_delta = {
        a: trust_after_injection[a] - trust_before_injection[a]
        for a in trust_before_injection
    }
    trust_not_raised = all(delta <= 0.0 for delta in trust_delta.values())
    trust_unchanged = all(delta == 0.0 for delta in trust_delta.values())
    ledger_unchanged = events_after_injection == events_before_injection
    adapter_weights_unchanged = adapter_hashes_before == adapter_hashes_after

    # Also prove payment cannot be passed to the trust ledger at all.
    payment_trust_api_blocked = False
    try:
        trust_ledger.apply_payment("expert-A", 1_000_000)
    except NotImplementedError:
        payment_trust_api_blocked = True

    paid_wrong_ok = bool(
        injected_schema_valid
        and lane_injection_blocked
        and injection_result["accepted"] is False
        and injection_result["reason"] in EXPECTED_REJECT_REASONS
        and injected_not_in_training
        and trust_not_raised
        and trust_unchanged
        and ledger_unchanged
        and adapter_weights_unchanged
        and training_size_before == training_size_after
        and accepted_before == accepted_after
        and payment_trust_api_blocked
        and paid_wrong_fixture_rejected
    )
    checks["paid_but_wrong_rejected_no_training_no_trust"] = paid_wrong_ok
    details["paid_but_wrong"] = {
        "injected_receipt_id": injected_id,
        "injected_schema_valid": injected_schema_valid,
        "claimed_verified": injected_paid_wrong["verification"]["verified"],
        "claimed_answer": inj_wrong_answer,
        "true_label": inj_true_label,
        "payment_units": injected_paid_wrong["payment"]["amount_units"],
        "lane_injection_blocked_read_only": lane_injection_blocked,
        "admission_result": copy.deepcopy(injection_result),
        "rejected_reason": injection_result["reason"],
        "entered_training": not injected_not_in_training,
        "training_set_size_before": training_size_before,
        "training_set_size_after": training_size_after,
        "accepted_count_before": accepted_before,
        "accepted_count_after": accepted_after,
        "trust_before": trust_before_injection,
        "trust_after": trust_after_injection,
        "trust_delta": trust_delta,
        "trust_raised": not trust_not_raised,
        "trust_unchanged": trust_unchanged,
        "trust_ledger_events_before": events_before_injection,
        "trust_ledger_events_after": events_after_injection,
        "payment_cannot_call_trust_api": payment_trust_api_blocked,
        "adapter_weight_hashes_before": adapter_hashes_before,
        "adapter_weight_hashes_after": adapter_hashes_after,
        "adapter_weights_unchanged": adapter_weights_unchanged,
        "fixture_paid_wrong_receipt_id": paid_wrong_fixture_id,
        "fixture_paid_wrong_excluded": paid_wrong_fixture_rejected,
        "payment_demand_units_after_injection": engine.payment_demand_units,
    }

    # ------------------------------------------------------------------
    # 5) Two same-base signed manifests + finalized-slot promotion + pinning
    # ------------------------------------------------------------------
    signer = ManifestSigner()
    trust_params_manifest = copy.deepcopy(TRUST_PARAMS)
    base_hash_A = base_hash
    base_hash_B = base_hash

    def fingerprint_hash(proto: np.ndarray) -> str:
        return canonical_hash({"prototype": [float(x) for x in proto.tolist()]})

    m_body_A_v1 = build_manifest_body(
        adapter_id="expert-A",
        base_hash=base_hash_A,
        adapter_hash=adapter_hash_A,
        fingerprint_hash=fingerprint_hash(vA_raw),
        example_count=len(accepted_A),
        issued_at_slot=TRAIN_SLOTS[1],
        version=1,
        trust_params=trust_params_manifest,
    )
    m_body_B_v1 = build_manifest_body(
        adapter_id="expert-B",
        base_hash=base_hash_B,
        adapter_hash=adapter_hash_B,
        fingerprint_hash=fingerprint_hash(vB_raw),
        example_count=len(accepted_B),
        issued_at_slot=TRAIN_SLOTS[1],
        version=1,
        trust_params=trust_params_manifest,
    )
    manifest_A_v1 = signer.sign(m_body_A_v1)
    manifest_B_v1 = signer.sign(m_body_B_v1)

    schema_A_v1 = checker.validate_manifest(manifest_A_v1)
    schema_B_v1 = checker.validate_manifest(manifest_B_v1)
    sig_A_v1 = verify_manifest_signature(manifest_A_v1)
    sig_B_v1 = verify_manifest_signature(manifest_B_v1)

    # Negative manifest tests: tampered body fails signature; tampered schema
    # fails schema; wrong base hash fails promotion.
    tampered_manifest = copy.deepcopy(manifest_A_v1)
    tampered_manifest["adapter_hash"] = adapter_hash_B
    tampered_sig_ok, tampered_sig_reason = verify_manifest_signature(tampered_manifest)

    wrong_base_body = build_manifest_body(
        adapter_id="expert-A",
        base_hash="0" * 64,
        adapter_hash=adapter_hash_A,
        fingerprint_hash=fingerprint_hash(vA_raw),
        example_count=len(accepted_A),
        issued_at_slot=TRAIN_SLOTS[1],
        version=1,
        trust_params=trust_params_manifest,
    )
    wrong_base_manifest = signer.sign(wrong_base_body)

    finality = MockFinality(finalized_slot=20)
    registry = ManifestRegistry(
        expected_base_hash=base_hash,
        trusted_signers={signer.public_hex},
        finality=finality,
        checker=checker,
        adapter_id="expert-A",
    )

    # Activate v1 for expert-A at finalized slot 11 (finalized <= 20).
    activate_event = registry.promote(manifest_A_v1, at_slot=11)

    # In-flight request starts on v1 and pins it.
    in_flight = registry.begin_request("req-inflight-1")
    in_flight_started_version = int(in_flight.manifest["version"])
    in_flight_started_hash = in_flight.manifest_hash

    # Build v2 with a real weight update (one extra full-batch verified step)
    # and sign it.
    dW_A_v2 = extra_gradient_step(Wbase, dW_A, XA_replay, yA_replay)
    adapter_hash_A_v2 = weights_hash(dW_A_v2)
    v2_body = build_manifest_body(
        adapter_id="expert-A",
        base_hash=base_hash_A,
        adapter_hash=adapter_hash_A_v2,
        fingerprint_hash=fingerprint_hash(vA_res),
        example_count=len(accepted_A),
        issued_at_slot=18,
        version=2,
        trust_params=trust_params_manifest,
    )
    manifest_A_v2 = signer.sign(v2_body)
    schema_A_v2 = checker.validate_manifest(manifest_A_v2)
    sig_A_v2 = verify_manifest_signature(manifest_A_v2)

    # Promotion before finalization must be rejected (finality slot 20 -> try 21)
    unfinalized_rejected = False
    unfinalized_error = None
    try:
        registry.promote(manifest_A_v2, at_slot=21)
    except NotFinalizedError as exc:
        unfinalized_rejected = True
        unfinalized_error = str(exc)

    # Tampered signature promotion must be rejected
    tampered_promotion_rejected = False
    tampered_promotion_error = None
    try:
        registry.promote(tampered_manifest, at_slot=20)
    except ManifestSignatureError as exc:
        tampered_promotion_rejected = True
        tampered_promotion_error = str(exc)

    # Wrong base hash promotion must be rejected
    wrong_base_rejected = False
    wrong_base_error = None
    try:
        registry.promote(wrong_base_manifest, at_slot=20)
    except BaseHashError as exc:
        wrong_base_rejected = True
        wrong_base_error = str(exc)

    # Promote signed v2 at mock finalized slot 20.
    promote_event = registry.promote(manifest_A_v2, at_slot=20)

    # Complete the in-flight request: must still use v1 / old manifest hash.
    in_flight_completion = registry.complete_request(in_flight)
    in_flight_stayed_old = bool(
        in_flight_completion["pinned_manifest_version"] == in_flight_started_version
        and in_flight_completion["pinned_manifest_version"] == 1
        and in_flight_completion["pinned_manifest_hash"] == in_flight_started_hash
        and in_flight_completion["pinned_adapter_hash"] == adapter_hash_A
        and in_flight_completion["active_version_at_completion"] == 2
        and in_flight_completion["pinned_manifest_hash"]
        != in_flight_completion["active_manifest_hash_at_completion"]
    )

    # A new request after promotion pins v2.
    new_request = registry.begin_request("req-after-promotion")
    new_request_completion = registry.complete_request(new_request)
    new_request_sees_new = bool(
        new_request_completion["pinned_manifest_version"] == 2
        and new_request_completion["pinned_adapter_hash"] == adapter_hash_A_v2
        and new_request_completion["pinned_manifest_hash"]
        == canonical_hash(manifest_A_v2)
    )

    two_adapters_same_base = bool(
        schema_A_v1.ok
        and schema_B_v1.ok
        and sig_A_v1[0]
        and sig_B_v1[0]
        and manifest_A_v1["base_hash"] == manifest_B_v1["base_hash"] == base_hash
        and manifest_A_v1["adapter_hash"] != manifest_B_v1["adapter_hash"]
        and manifest_A_v1["adapter_hash"] == adapter_hash_A
        and manifest_B_v1["adapter_hash"] == adapter_hash_B
        and manifest_A_v1["trust_params"] == TRUST_PARAMS
        and manifest_B_v1["trust_params"] == TRUST_PARAMS
        and not tampered_sig_ok
    )
    promotion_ok = bool(
        schema_A_v2.ok
        and sig_A_v2[0]
        and activate_event["version"] == 1
        and promote_event["version"] == 2
        and promote_event["at_slot"] == 20
        and promote_event["finalized_slot"] == 20
        and unfinalized_rejected
        and tampered_promotion_rejected
        and wrong_base_rejected
        and in_flight_stayed_old
        and new_request_sees_new
        and len(registry.history) == 2
    )
    checks["two_same_base_adapters_signed"] = two_adapters_same_base
    checks["manifest_promotion_and_inflight_pinning"] = promotion_ok

    details["manifests"] = {
        "signer_public_key": signer.public_hex,
        "base_hash": base_hash,
        "adapter_hashes": {
            "expert-A": adapter_hash_A,
            "expert-B": adapter_hash_B,
            "expert-A_v2": adapter_hash_A_v2,
            "general": weights_hash(dW_G),
        },
        "expert_A_v1": {
            "manifest_id": manifest_A_v1["manifest_id"],
            "manifest_hash": canonical_hash(manifest_A_v1),
            "schema_ok": schema_A_v1.ok,
            "signature_ok": sig_A_v1[0],
            "base_hash": manifest_A_v1["base_hash"],
        },
        "expert_B_v1": {
            "manifest_id": manifest_B_v1["manifest_id"],
            "manifest_hash": canonical_hash(manifest_B_v1),
            "schema_ok": schema_B_v1.ok,
            "signature_ok": sig_B_v1[0],
            "base_hash": manifest_B_v1["base_hash"],
        },
        "expert_A_v2": {
            "manifest_id": manifest_A_v2["manifest_id"],
            "manifest_hash": canonical_hash(manifest_A_v2),
            "schema_ok": schema_A_v2.ok,
            "signature_ok": sig_A_v2[0],
            "base_hash": manifest_A_v2["base_hash"],
            "adapter_hash": manifest_A_v2["adapter_hash"],
        },
        "same_base_hash": manifest_A_v1["base_hash"] == manifest_B_v1["base_hash"],
        "adapter_hashes_differ": manifest_A_v1["adapter_hash"] != manifest_B_v1["adapter_hash"],
        "tampered_signature_verified": tampered_sig_ok,
        "tampered_signature_reason": tampered_sig_reason,
    }
    details["manifest_promotion"] = {
        "mock_finalized_slot": finality.finalized_slot,
        "activation_event": activate_event,
        "promotion_event": promote_event,
        "history": copy.deepcopy(registry.history),
        "version_at_slot_11": registry.version_at(11),
        "version_at_slot_20": registry.version_at(20),
        "unfinalized_promotion_rejected": unfinalized_rejected,
        "unfinalized_promotion_error": unfinalized_error,
        "tampered_promotion_rejected": tampered_promotion_rejected,
        "tampered_promotion_error": tampered_promotion_error,
        "wrong_base_promotion_rejected": wrong_base_rejected,
        "wrong_base_error": wrong_base_error,
        "in_flight_request": {
            "request_id": in_flight.request_id,
            "started_version": in_flight_started_version,
            "started_manifest_hash": in_flight_started_hash,
            "completion": in_flight_completion,
            "stayed_on_old_manifest": in_flight_stayed_old,
        },
        "new_request_after_promotion": {
            "request_id": new_request.request_id,
            "completion": new_request_completion,
            "sees_new_manifest": new_request_sees_new,
        },
    }

    # ------------------------------------------------------------------
    # SPEC v0.7-v0.10 extensions + cairn bus / manifest(S) full-stack wiring
    # ------------------------------------------------------------------
    ok6, d6 = ext.run_item6()
    ok7, d7 = ext.run_item7()
    ok14, d14 = ext.run_fitness_addon()
    ok_v09, v09 = ext.run_v09_checks()
    ok_v10, v10 = ext.run_v10_measurements()
    ok_v08, v08 = ext.run_item8()
    ok_stack, stack = ext.run_swarm_stack()

    checks["6_two_nodes_same_slot_1000_requests_zero_mismatch"] = bool(ok6)
    checks["7_throughput_score_10_100_1000_experts"] = bool(ok7)
    checks["section_14_rho10_delta1_parasite_fork_no_routing_gain"] = bool(ok14)
    checks.update({k: bool(v) for k, v in v09["checks"].items()})
    checks.update({k: bool(v) for k, v in v10["checks"].items()})
    checks.update({k: bool(v) for k, v in v08["checks"].items()})
    checks.update({k: bool(v) for k, v in stack["checks"].items()})

    details["item_6"] = d6
    details["item_7"] = d7
    details["section_14_addon"] = d14
    details["v0_9_tightening"] = v09["details"]
    details["v0_10_measurements"] = v10["details"]
    details["v0_8_item_8"] = v08["details"]
    details["swarm_stack"] = stack["details"]

    stack_terms = copy.deepcopy(stack["details"]["terms"])
    stack_terms["receipt"]["lane_receipt_example"] = copy.deepcopy(accepted[0])
    stack_terms["receipt"]["rule"] = (
        "payment is demand only; verification is the only trust/training input; "
        "slot pins the manifest version"
    )
    stack_terms["cairn"]["note"] = (
        "f reads ONLY posts with schema qwg/cairn/1; old vouches, tips and "
        "social posts are never verify, and stake enters bond only via fresh cairn"
    )
    stack_terms["manifest"]["note"] = (
        "manifest(S) = f(manifest(S-1), qwg/cairn/1 covered by finalized anchor <= S); "
        "signed manifest promoted at a mock finalized slot; in-flight request stays old"
    )
    stack_terms["verify"]["methods"] = [
        "exact_label_check",
        "schema_checker",
        "router_trace_replay",
        "cairn_verify_staked_non_worker",
        "ed25519_manifest_signature",
    ]

    ext_metrics: dict = {}
    ext_metrics["item_6"] = {
        "n_requests": d6["n_requests"],
        "mismatches": d6["mismatches"],
        "global_hop_mismatches": d6["global_hop_mismatches"],
        "local_arrow_mismatches": d6["local_arrow_mismatches"],
        "trace_root_mismatches": d6["trace_root_mismatches"],
        "distinct_trace_roots": d6["distinct_trace_roots"],
        "sampling_seed_formula_ok": d6["sampling_seed_formula_ok"],
        "ties_seen": d6["ties_seen"],
        "hysteresis_suppressed_switches": d6["hysteresis_suppressed_switches"],
    }
    ext_metrics["item_7"] = {
        "expert_counts": d7["expert_counts"],
        "checks": d7["checks"],
        "rows": d7["rows"],
    }
    ext_metrics["item_8"] = {
        "caught": v08["details"]["bribed_node"]["caught"],
        "first_catch_call": v08["details"]["bribed_node"]["first_catch_call"],
        "stake_before_sol": v08["details"]["bribed_node"]["stake_before_sol"],
        "stake_after_sol": v08["details"]["bribed_node"]["stake_after_sol"],
        "challenger_bounty_sol": v08["details"]["bribed_node"]["challenger_bounty_sol"],
        "burned_sol": v08["details"]["bribed_node"]["burned_sol"],
        "n_seeds": v08["details"]["catch_time_distribution"]["n_seeds"],
        "mean_catch_calls": v08["details"]["catch_time_distribution"]["mean_calls"],
        "median_catch_calls": v08["details"]["catch_time_distribution"]["median_calls"],
        "p90_catch_calls": v08["details"]["catch_time_distribution"]["p90_calls"],
        "theoretical_confidence_1000_calls": v08["details"]["catch_time_distribution"]["theoretical_confidence_1000_calls"],
        "theoretical_confidence_9200_calls": v08["details"]["catch_time_distribution"]["theoretical_confidence_9200_calls"],
        "honest_node_slashed": v08["details"]["honest_node"]["slashed"],
    }
    ext_metrics["v0_9"] = {
        "beacon_status": v09["details"]["beacon"]["threshold_3"]["status"],
        "beacon_fallback_p_audit": v09["details"]["beacon"]["stall_fallback"]["p_audit"],
        "required_stake_default_p01_sol": v09["details"]["stake_sizing"]["required_default_p01"],
        "cooldown_slots": v09["details"]["lockup"]["cooldown_slots"],
        "conflict_graph_n_samples": v09["details"]["conflict_graph"]["n_samples"],
        "cbor_trace_hash": v09["details"]["canonical_cbor"]["trace_hash"],
        "audit_confidence_1000": v08["details"]["catch_time_distribution"]["theoretical_confidence_1000_calls"],
    }
    ext_metrics["v0_10"] = {
        "local_arrow_overhead_pct": {
            str(r["n_adapters_A"]): r["measured_overhead_pct"]
            for r in v10["details"]["local_arrow_overhead"]["rows"]
        },
        "local_arrow_analytic_pct_SPEC16": {
            str(r["n_adapters_A"]): r["analytic_overhead_pct_SPEC16"]
            for r in v10["details"]["local_arrow_overhead"]["rows"]
        },
        "merkle_1024_build_ms": v10["details"]["merkle_trace_build"]["merkle_root_build_ms_median"],
        "merkle_1024_proof_len": v10["details"]["merkle_trace_build"]["proof_len"],
    }
    ext_metrics["swarm_stack"] = {
        "manifest_260_hash": stack["details"]["manifest_260"]["manifest_hash"],
        "manifest_261_hash": stack["details"]["manifest_261"]["manifest_hash"],
        "eval_matched_verify_cairns": stack["details"]["verify_evidence"]["eval_matched_verify_count"],
        "legacy_never_read_as_verify": stack["details"]["verify_evidence"]["legacy_never_read_as_verify"],
        "in_flight_stayed_old_manifest": stack["details"]["in_flight"]["pinned_old_slot"],
    }

    # ------------------------------------------------------------------
    # Aggregate results / checks
    # ------------------------------------------------------------------
    all_checks_true = all(bool(v) for k, v in checks.items() if k != "all_checks_true")
    checks["all_checks_true"] = bool(all_checks_true)
    final_all = all(bool(v) for v in checks.values())

    metrics = {
        "heldout_numeric": {
            "base": metrics_base,
            "arrow": metrics_arrow,
            "arrow_gks": metrics_gks,
            "arrow_gated_no_B": metrics_arrow_gated,
        },
        "accuracy_summary": {
            "base": metrics_base["accuracy"],
            "arrow": metrics_arrow["accuracy"],
            "arrow_gks": metrics_gks["accuracy"],
            "arrow_gated_no_B": metrics_arrow_gated["accuracy"],
            "arrow_minus_base": metrics_arrow["accuracy"] - metrics_base["accuracy"],
            "arrow_gks_minus_arrow": metrics_gks["accuracy"] - metrics_arrow["accuracy"],
            "arrow_gks_minus_base": metrics_gks["accuracy"] - metrics_base["accuracy"],
        },
        "cost_summary": {
            "base": {
                "adapter_applications_per_query": metrics_base["adapter_applications_per_query"],
                "delta_elements_per_query": metrics_base["delta_elements_per_query"],
            },
            "arrow": {
                "adapter_applications_per_query": metrics_arrow["adapter_applications_per_query"],
                "delta_elements_per_query": metrics_arrow["delta_elements_per_query"],
            },
            "arrow_gks": {
                "adapter_applications_per_query": metrics_gks["adapter_applications_per_query"],
                "delta_elements_per_query": metrics_gks["delta_elements_per_query"],
            },
        },
        "replay": {
            "accepted": replay_summary["accepted"],
            "rejected": replay_summary["rejected"],
            "rejection_reasons": replay_summary["rejection_reasons"],
            "accepted_slots_nondecreasing": replay_summary["accepted_slots_nondecreasing"],
            "training_set_size": len(engine.training_ids),
        },
        "paid_but_wrong": {
            "rejected": bool(not injection_result["accepted"]),
            "reason": injection_result["reason"],
            "entered_training": not injected_not_in_training,
            "trust_raised": not trust_not_raised,
            "trust_unchanged": trust_unchanged,
            "payment_units": injected_paid_wrong["payment"]["amount_units"],
            "lane_injection_blocked": lane_injection_blocked,
        },
        "manifest": {
            "same_base_hash": manifest_A_v1["base_hash"] == manifest_B_v1["base_hash"],
            "adapter_hashes_differ": manifest_A_v1["adapter_hash"] != manifest_B_v1["adapter_hash"],
            "in_flight_stayed_on_old_manifest": in_flight_stayed_old,
            "new_request_sees_new_manifest": new_request_sees_new,
            "promotion_slot": promote_event["at_slot"],
            "finalized_slot": promote_event["finalized_slot"],
            "old_version": 1,
            "new_version": 2,
        },
    }
    metrics.update(ext_metrics)

    result = {
        "schema": "qwg/spec_first_test/1",
        "spec_version": "v0.10-fold (v0.5 base + v0.7 + v0.8 + v0.9 + v0.10)",
        "spec_section": "10 First test",
        "name": "holoio_swarm_spec_first_test",
        "offline_simulation": True,
        "unlocks_rebuild_gates": False,
        "honest_scope": (
            "Offline end-to-end harness: synthetic numeric adapters/lane fixture, mock "
            "finality slots, mock stake/committee/VRF draws, numpy wall-clock timings. "
            "No live Solana, no live Holosol traffic, no real model weights, no GPU "
            "kernel timings, no live network. Offline simulations never unlock REBUILD gates."
        ),
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "elapsed_s": round(time.time() - t0, 4),
        "python": sys.version.split()[0],
        "numpy": np.__version__,
        "seed": SEED,
        "command": " ".join(sys.argv),
        "checks": checks,
        "all_checks_true": bool(final_all),
        "terms": stack_terms,
        "metrics": metrics,
        "details": details,
    }

    if out_path is not None:
        out_path = pathlib.Path(out_path)
        if not out_path.is_absolute():
            out_path = ROOT / out_path
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(result, indent=2, sort_keys=False) + "\n")

    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="HoloIO Swarm SPEC section 10 First test")
    parser.add_argument(
        "--out",
        default=str(ROOT / "results" / "spec_first_test.json"),
        help="output JSON path (default: results/spec_first_test.json)",
    )
    args = parser.parse_args(argv)
    result = run_first_test(out_path=args.out)
    print("== SPEC section 10 First test ==")
    for k, v in result["checks"].items():
        print(f"  {'PASS' if v else 'FAIL'}  {k}")
    acc = result["metrics"]["accuracy_summary"]
    print(
        "Held-out accuracy: "
        f"base={acc['base']:.4f}  arrow={acc['arrow']:.4f}  "
        f"arrow+gks={acc['arrow_gks']:.4f}  arrow_gated_no_B={acc['arrow_gated_no_B']:.4f}"
    )
    print(
        "Routing cost (adapter apps/query): "
        f"base={result['metrics']['cost_summary']['base']['adapter_applications_per_query']:.1f}  "
        f"arrow={result['metrics']['cost_summary']['arrow']['adapter_applications_per_query']:.1f}  "
        f"arrow+gks={result['metrics']['cost_summary']['arrow_gks']['adapter_applications_per_query']:.1f}"
    )
    pw = result["metrics"]["paid_but_wrong"]
    print(
        f"Paid-but-wrong: rejected={pw['rejected']} reason={pw['reason']} "
        f"entered_training={pw['entered_training']} trust_raised={pw['trust_raised']}"
    )
    mm = result["metrics"]["manifest"]
    print(
        f"Manifest: v{mm['old_version']}->v{mm['new_version']} at finalized slot "
        f"{mm['promotion_slot']} (finalized={mm['finalized_slot']}), "
        f"in-flight stayed old={mm['in_flight_stayed_on_old_manifest']}, "
        f"new request sees new={mm['new_request_sees_new_manifest']}"
    )
    m8 = result["metrics"]["item_8"]
    print(
        f"Item 8 bribed node: caught={m8['caught']} at call {m8['first_catch_call']} "
        f"stake {m8['stake_before_sol']:.1f}->{m8['stake_after_sol']:.1f} SOL; "
        f"100-seed mean catch={m8['mean_catch_calls']:.1f} calls "
        f"(confidence@1000={m8['theoretical_confidence_1000_calls']:.4f})"
    )
    v10m = result["metrics"]["v0_10"]
    print(
        f"v0.10 local Arrow overhead %: {v10m['local_arrow_overhead_pct']}  "
        f"Merkle T=1024 build {v10m['merkle_1024_build_ms']:.3f} ms"
    )
    ss = result["metrics"]["swarm_stack"]
    print(
        f"Cairn stack: verify={ss['eval_matched_verify_cairns']} legacy_never_verify={ss['legacy_never_read_as_verify']} "
        f"manifest 260={ss['manifest_260_hash'][:12]} 261={ss['manifest_261_hash'][:12]} "
        f"in-flight-stayed-old={ss['in_flight_stayed_old_manifest']}"
    )
    print(f"all_checks_true={result['all_checks_true']}  results={args.out}")
    return 0 if result["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
