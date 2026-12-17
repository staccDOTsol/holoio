#!/usr/bin/env python3
"""Offline sim/evidence generator for the real signed hr1 X-Holo-Receipt (w41).

Exercises the exact codec, mock aichat/holo-gw issuers, tamper rejection,
replay OK/mismatch, header <=1024 bytes, and payment/verification/trust
separation.  Writes ``results/real_receipt_sim.json`` with all checks true.

Run:
    /Users/stacc/holoio/.venv/bin/python scripts/real_receipt_sim.py
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import sys
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from swarm.real_receipt import (  # noqa: E402
    F_VERSION,
    HEADER_NAME,
    MAX_HEADER_BYTES,
    RECEIPT_VERSION,
    MockRealIssuer,
    ReceiptError,
    ReceiptSigner,
    ReplayError,
    TrustLedger,
    attach_verification,
    canonical_bytes,
    decode_receipt,
    inspect_header,
    looks_like_temp_header,
    make_receipt,
    make_receipt_for_bytes,
    replay_check,
    replay_receipt,
    sha256_hex,
    training_eligible,
    validate_receipt,
    verification_is_valid,
)

KEY_HEX = "00112233445566778899aabbccddeeff00112233445566778899aabbccddeeff"
KEY = bytes.fromhex(KEY_HEX)
KEY_ID = "holo-gw"
SIGNER = ReceiptSigner(KEY, KEY_ID)
SLOT = 350_000_123
FINALIZED_SLOT = 350_000_456
MODELS_BODY = json.dumps(
    {"object": "list", "manifest_slot": FINALIZED_SLOT, "f": F_VERSION, "data": [{"id": "holoio-1"}]},
    sort_keys=True,
    separators=(",", ":"),
).encode("utf-8")
RPC_BODY = json.dumps(
    {"jsonrpc": "2.0", "id": 1, "result": FINALIZED_SLOT, "manifest_slot": FINALIZED_SLOT, "f": F_VERSION},
    sort_keys=True,
    separators=(",", ":"),
).encode("utf-8")


def _expect_error(fn) -> bool:
    try:
        fn()
    except ReceiptError:
        return True
    return False


def main() -> Dict[str, Any]:
    # ---- mock issuers -----------------------------------------------------
    aichat = MockRealIssuer(SIGNER, lambda: FINALIZED_SLOT, kind="inference")
    holo_gw = MockRealIssuer(SIGNER, FINALIZED_SLOT, kind="rpc")

    models_resp = aichat.models(
        {"manifest_slot": FINALIZED_SLOT, "f": F_VERSION, "data": [{"id": "holoio-1"}]},
        payment={"method": "free"},
    )
    rpc_resp = holo_gw.rpc(
        FINALIZED_SLOT,
        payment={
            "method": "x402",
            "tx": "mocktx-0001",
            "payer": "0xpayer",
            "amount": "500",
            "resource": "/",
        },
    )
    models_header = models_resp.header_value or ""
    rpc_header = rpc_resp.header_value or ""

    models_receipt = decode_receipt(models_header, {KEY_ID: KEY})
    rpc_receipt = decode_receipt(rpc_header, KEY)

    # replay checks against exact response bytes
    models_replay = replay_check(
        models_header,
        KEY,
        models_resp.body,
        expected_kind="inference",
        expected_slot=FINALIZED_SLOT,
        expected_f=F_VERSION,
    )
    rpc_replay = replay_check(
        rpc_header,
        {KEY_ID: KEY},
        rpc_resp.body,
        expected_kind="rpc",
        expected_slot=FINALIZED_SLOT,
        expected_f=F_VERSION,
    )
    replay_mismatch = replay_check(models_header, KEY, models_resp.body + b" ")

    # tamper / bad inputs
    p, kid, payload_b64, mac_b64 = models_header.split(".")
    bad_mac = ("A" if mac_b64[0] != "A" else "B") + mac_b64[1:]
    tampered_mac = ".".join([p, kid, payload_b64, bad_mac])
    other = make_receipt_for_bytes(
        kind="inference", receipt_id="call-other", slot=FINALIZED_SLOT, response_bytes=models_resp.body
    )
    other_b64 = base64.urlsafe_b64encode(canonical_bytes(other)).rstrip(b"=").decode()
    tampered_payload = ".".join([p, kid, other_b64, mac_b64])
    noncanon_payload = json.dumps(
        {k: models_receipt[k] for k in reversed(list(models_receipt))}, separators=(",", ":")
    ).encode()
    noncanon_b64 = base64.urlsafe_b64encode(noncanon_payload).rstrip(b"=").decode()
    noncanon_signing = f"hr1.{KEY_ID}.{noncanon_b64}"
    noncanon_mac = base64.urlsafe_b64encode(
        hmac.new(KEY, noncanon_signing.encode(), hashlib.sha256).digest()
    ).rstrip(b"=").decode()
    noncanon_header = f"{noncanon_signing}.{noncanon_mac}"

    temp_header = "holoio.v1.1797470536267.090037fd"

    # header sizes across payment shapes
    pow_receipt = make_receipt_for_bytes(
        kind="inference",
        receipt_id="inference-pow",
        slot=FINALIZED_SLOT,
        response_bytes=MODELS_BODY,
        payment={"method": "micro_pow", "challenge": "ab" * 32, "nonce": 42, "bits": 8},
    )
    x402_receipt = make_receipt_for_bytes(
        kind="rpc",
        receipt_id="rpc-x402",
        slot=FINALIZED_SLOT,
        response_bytes=RPC_BODY,
        payment={
            "method": "x402",
            "tx": "a" * 64,
            "payer": "b" * 44,
            "amount": "999999999999",
            "resource": "/holoio/v1/run",
        },
        verification={"status": "verified", "ref": "verify:" + "c" * 64},
    )
    optional_receipt = make_receipt_for_bytes(
        kind="inference",
        receipt_id="inference-routed",
        slot=FINALIZED_SLOT,
        response_bytes=MODELS_BODY,
        payment={"method": "free"},
        manifest="sha256:" + "ab" * 32,
        manifest_sha256="cd" * 32,
        seed="00" * 32,
        trace_root="ef" * 32,
    )
    headers_by_shape = {
        "free": models_header,
        "micro_pow": SIGNER.encode(pow_receipt),
        "x402_verified": SIGNER.encode(x402_receipt),
        "optional_routed": SIGNER.encode(optional_receipt),
    }
    header_sizes = {name: len(h.encode("ascii")) for name, h in headers_by_shape.items()}
    roundtrip_by_shape = {
        name: decode_receipt(h, KEY) for name, h in headers_by_shape.items()
    }

    # ---- payment never affects verification / trust -----------------------
    free_rcpt = aichat.emit(MODELS_BODY, payment={"method": "free"}).receipt
    x402_rcpt = aichat.emit(
        MODELS_BODY,
        payment={
            "method": "x402",
            "tx": "tx-2",
            "payer": "payer-2",
            "amount": "123456",
            "resource": "/v1/models",
        },
    ).receipt
    pow_rcpt = aichat.emit(
        MODELS_BODY,
        payment={"method": "micro_pow", "challenge": "ab" * 32, "nonce": 9, "bits": 8},
    ).receipt
    same_verification = (
        free_rcpt["verification"] == x402_rcpt["verification"] == pow_rcpt["verification"]
        == {"status": "unverified", "ref": None}
    )
    same_body_slot = (
        free_rcpt["body"] == x402_rcpt["body"] == pow_rcpt["body"] == sha256_hex(MODELS_BODY)
        and free_rcpt["slot"] == x402_rcpt["slot"] == FINALIZED_SLOT
    )

    ledger_free = TrustLedger(alpha=0.5)
    ledger_paid = TrustLedger(alpha=0.5)
    unverified_delta_free = ledger_free.observe(free_rcpt, expert="holoio-1")
    unverified_delta_paid = ledger_paid.observe(x402_rcpt, expert="holoio-1")
    unverified_training_free = list(ledger_free.training)
    unverified_training_paid = list(ledger_paid.training)
    ref = f"verify:ftl-sim:slot:{FINALIZED_SLOT}"
    verified_free = attach_verification(free_rcpt, "verified", ref)
    verified_paid = attach_verification(x402_rcpt, "verified", ref)
    verified_delta_free = ledger_free.observe(verified_free, expert="holoio-1")
    verified_delta_paid = ledger_paid.observe(verified_paid, expert="holoio-1")
    wrong_ledger = TrustLedger(alpha=0.5, initial=0.8)
    paid_wrong = attach_verification(x402_rcpt, "failed", "verify:ftl-sim:mismatch")
    paid_wrong_delta = wrong_ledger.observe(paid_wrong, expert="holoio-1")

    # ---- checks -----------------------------------------------------------
    checks: Dict[str, bool] = {
        "codec_w20_header_format": all(
            h.startswith(f"hr1.{KEY_ID}.") and h.count(".") == 3 and h.isascii()
            for h in headers_by_shape.values()
        ),
        "receipt_schema_exact_w20": set(models_receipt)
        == {"v", "kind", "id", "slot", "f", "body", "payment", "verification"}
        and set(rpc_receipt)
        == {"v", "kind", "id", "slot", "f", "body", "payment", "verification"}
        and models_receipt["v"] == RECEIPT_VERSION
        and models_receipt["f"] == F_VERSION
        and rpc_receipt["kind"] == "rpc"
        and models_receipt["kind"] == "inference",
        "header_name_is_x_holo_receipt": HEADER_NAME == "X-Holo-Receipt"
        and all(HEADER_NAME in resp.headers for resp in (models_resp, rpc_resp)),
        "mock_aichat_models_receipt_real": models_receipt["body"] == sha256_hex(models_resp.body)
        and models_receipt["slot"] == FINALIZED_SLOT
        and models_receipt["payment"] == {"method": "free"},
        "mock_holo_gw_rpc_receipt_real": rpc_receipt["body"] == sha256_hex(rpc_resp.body)
        and rpc_receipt["slot"] == FINALIZED_SLOT
        and rpc_receipt["payment"]["method"] == "x402",
        "header_size_le_1024": all(size <= MAX_HEADER_BYTES for size in header_sizes.values()),
        "roundtrip_all_shapes": all(
            roundtrip_by_shape[name] == decode_receipt(h, KEY)
            for name, h in headers_by_shape.items()
        ),
        "optional_fields_roundtrip": optional_receipt["trace_root"] == "ef" * 32
        and optional_receipt["manifest_sha256"] == "cd" * 32
        and optional_receipt["seed"] == "00" * 32
        and decode_receipt(SIGNER.encode(optional_receipt), KEY) == optional_receipt,
        "replay_ok_aichat": models_replay["ok"] and all(models_replay["checks"].values()),
        "replay_ok_holo_gw": rpc_replay["ok"] and all(rpc_replay["checks"].values()),
        "replay_recomputes_exact_body_hash": models_replay["recomputed_body"] == sha256_hex(models_resp.body)
        and rpc_replay["recomputed_body"] == sha256_hex(rpc_resp.body),
        "replay_mismatch_rejected": not replay_mismatch["ok"]
        and not replay_mismatch["checks"]["body_hash_matches"],
        "replay_slot_mismatch_rejected": not replay_check(
            models_header, KEY, models_resp.body, expected_slot=FINALIZED_SLOT + 1
        )["ok"],
        "replay_f_mismatch_rejected": not replay_check(
            models_header, KEY, models_resp.body, expected_f="holo-f/2"
        )["ok"],
        "replay_kind_mismatch_rejected": not replay_check(
            models_header, KEY, models_resp.body, expected_kind="rpc"
        )["ok"],
        "replay_raises_on_mismatch": _expect_error(
            lambda: replay_receipt(models_header, KEY, models_resp.body + b"x")
        ),
        "tampered_mac_rejected": _expect_error(lambda: SIGNER.decode(tampered_mac))
        and not replay_check(tampered_mac, KEY, models_resp.body)["ok"],
        "tampered_payload_rejected": _expect_error(lambda: SIGNER.decode(tampered_payload)),
        "wrong_key_rejected": _expect_error(lambda: decode_receipt(models_header, b"wrong-key-0123456789")),
        "wrong_key_id_rejected": _expect_error(lambda: decode_receipt(models_header, {"other": KEY})),
        "noncanonical_payload_rejected": _expect_error(lambda: SIGNER.decode(noncanon_header)),
        "timestamp_random_stub_rejected": _expect_error(lambda: decode_receipt(temp_header, KEY))
        and looks_like_temp_header(temp_header)
        and "NOT a receipt" in (replay_check(temp_header, KEY, models_resp.body)["error"] or ""),
        "unknown_extra_field_rejected": _expect_error(
            lambda: validate_receipt({**models_receipt, "extra": 1})
        ),
        "bad_slot_rejected": _expect_error(
            lambda: validate_receipt({**models_receipt, "slot": -1})
        )
        and _expect_error(lambda: validate_receipt({**models_receipt, "slot": True})),
        "bad_f_rejected": _expect_error(
            lambda: validate_receipt({**models_receipt, "f": "v1"})
        ),
        "bad_body_rejected": _expect_error(
            lambda: validate_receipt({**models_receipt, "body": "zz" * 32})
        ),
        "payment_truth_label_rejected": _expect_error(
            lambda: validate_receipt({**models_receipt, "payment": {"method": "free", "truth": "verified"}})
        )
        and _expect_error(
            lambda: validate_receipt({**models_receipt, "payment": {"method": "cash"}})
        ),
        "verification_separate_from_payment": same_verification and same_body_slot,
        "payment_never_moves_unverified_trust": unverified_delta_free == unverified_delta_paid == 0.0
        and unverified_training_free == []
        and unverified_training_paid == [],
        "payment_never_changes_verified_trust": abs(verified_delta_free - verified_delta_paid) < 1e-15
        and abs(ledger_free.current("holoio-1") - ledger_paid.current("holoio-1")) < 1e-15
        and len(ledger_free.training) == len(ledger_paid.training) == 1,
        "paid_but_wrong_rejected_from_training": paid_wrong_delta < 0.0
        and wrong_ledger.training == []
        and wrong_ledger.rejected[-1]["reason"] == "paid_but_wrong"
        and not training_eligible(paid_wrong)
        and training_eligible(verified_paid)
        and verification_is_valid(verified_paid),
        "inspect_header_structural_ok": inspect_header(models_header)["receipt"] == models_receipt,
        "free_payment_accepted_and_x402_shape_ok": validate_receipt(
            make_receipt_for_bytes(
                kind="inference",
                receipt_id="free-1",
                slot=FINALIZED_SLOT,
                response_bytes=MODELS_BODY,
                payment={"method": "free"},
            )
        )["payment"] == {"method": "free"}
        and roundtrip_by_shape["x402_verified"]["payment"]["method"] == "x402",
    }

    all_checks = all(checks.values())
    evidence: Dict[str, Any] = {
        "worker": "w41_real_receipt",
        "status": "offline_sim_only_not_live",
        "live_gateways": "temporary timestamp+random X-Holo-Receipt still live until deploy; see RESULT.md",
        "schema": {
            "header_name": HEADER_NAME,
            "header_format": "hr1.<key_id>.<base64url(canonical-json receipt)>.<base64url(HMAC-SHA256)>",
            "receipt_version": RECEIPT_VERSION,
            "f_version": F_VERSION,
            "max_header_bytes": MAX_HEADER_BYTES,
            "required_fields": ["v", "kind", "id", "slot", "f", "body", "payment", "verification"],
            "optional_fields": ["manifest", "manifest_sha256", "manifest_hash", "seed", "trace_root"],
            "payment_methods": ["free", "micro_pow", "x402", None],
            "key_id": KEY_ID,
            "key_hex_for_tests_only": KEY_HEX,
            "slot": FINALIZED_SLOT,
        },
        "mock_issuers": {
            "aichat_models": {
                "status": models_resp.status,
                "header_bytes": len(models_header.encode("ascii")),
                "receipt": models_receipt,
                "header_value": models_header,
                "body_sha256": sha256_hex(models_resp.body),
            },
            "holo_gw_rpc": {
                "status": rpc_resp.status,
                "header_bytes": len(rpc_header.encode("ascii")),
                "receipt": rpc_receipt,
                "header_value": rpc_header,
                "body_sha256": sha256_hex(rpc_resp.body),
            },
        },
        "header_sizes": header_sizes,
        "replay": {
            "aichat_models": models_replay,
            "holo_gw_rpc": rpc_replay,
            "mismatch": replay_mismatch,
        },
        "tamper": {
            "tampered_mac_rejected": checks["tampered_mac_rejected"],
            "tampered_payload_rejected": checks["tampered_payload_rejected"],
            "wrong_key_rejected": checks["wrong_key_rejected"],
            "noncanonical_payload_rejected": checks["noncanonical_payload_rejected"],
            "timestamp_random_stub_rejected": checks["timestamp_random_stub_rejected"],
            "temp_header_sample": temp_header,
        },
        "trust_separation": {
            "unverified_delta_free": unverified_delta_free,
            "unverified_delta_paid": unverified_delta_paid,
            "verified_delta_free": verified_delta_free,
            "verified_delta_paid": verified_delta_paid,
            "ledger_free_final_trust": ledger_free.current("holoio-1"),
            "ledger_paid_final_trust": ledger_paid.current("holoio-1"),
            "verified_free_payment": verified_free["payment"],
            "verified_paid_payment": verified_paid["payment"],
            "verified_free_verification": verified_free["verification"],
            "verified_paid_verification": verified_paid["verification"],
            "paid_but_wrong_delta": paid_wrong_delta,
            "paid_but_wrong_rejected_reason": wrong_ledger.rejected[-1]["reason"],
            "paid_but_wrong_training_eligible": training_eligible(paid_wrong),
        },
        "checks": checks,
        "all_checks": all_checks,
        "all_checks_true": all_checks,
    }
    return evidence


if __name__ == "__main__":
    evidence = main()
    out = ROOT / "results" / "real_receipt_sim.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    failed = [k for k, v in evidence["checks"].items() if not v]
    print(f"wrote {out}")
    print(f"checks: {len(evidence['checks']) - len(failed)}/{len(evidence['checks'])} pass")
    if failed:
        print("FAILED:", failed)
        sys.exit(1)
