#!/usr/bin/env python3
"""Demo/evidence generator for X-Holo-Receipt headers (w20_receipt_headers).

Writes results/gateway_receipt_demo.json using the mock aichat gateway and
mock holo-gw x402 RPC gateway.  Run:

    /Users/stacc/holoio/.venv/bin/python scripts/gateway_receipt_demo.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from swarm.gateway_receipt import (  # noqa: E402
    F_VERSION,
    HEADER_NAME,
    RECEIPT_VERSION,
    MockAichatGateway,
    MockHoloGw,
    MockX402,
    ReceiptError,
    ReceiptSigner,
    TrustLedger,
    attach_verification,
    canonical_experts,
    decode_receipt,
    manifest_digest,
    micro_pow_challenge,
    sha256_hex,
    solve_micro_pow,
    training_eligible,
    verification_is_valid,
)

SLOT = 350_000_123
SIGNER = ReceiptSigner(b"w20-demo-signing-key-0123456789", "node-w20-demo")

MANIFEST = {
    "slot": SLOT,
    "f": F_VERSION,
    "experts": [
        {
            "id": "qwen-solana-v1",
            "adapter_hash": "sha256:" + "a1" * 32,
            "base_hash": "sha256:" + "b0" * 32,
            "parent": None,
            "domain": "solana-idl",
            "trust": 0.82,
            "canonical": True,
        },
        {
            "id": "qwen-solana-v2",
            "adapter_hash": "sha256:" + "a2" * 32,
            "base_hash": "sha256:" + "b0" * 32,
            "parent": "qwen-solana-v1",
            "domain": "solana-idl",
            "trust": 0.64,
            "canonical": True,
        },
        {
            "id": "qwen-ftl-v1",
            "adapter_hash": "sha256:" + "a3" * 32,
            "base_hash": "sha256:" + "b0" * 32,
            "parent": None,
            "domain": "ftl-dex",
            "trust": 0.75,
            "canonical": True,
        },
        {
            "id": "qwen-draft-v3",
            "adapter_hash": "sha256:" + "a4" * 32,
            "base_hash": "sha256:" + "b0" * 32,
            "parent": "qwen-solana-v2",
            "domain": "solana-idl",
            "trust": 0.99,
            "canonical": False,
        },
    ],
}


def main() -> Dict[str, Any]:
    canonical = canonical_experts(MANIFEST)
    digest = manifest_digest(MANIFEST)

    # ---- Mock aichat.fyi gateway -----------------------------------------
    aichat = MockAichatGateway(MANIFEST, SIGNER, micro_pow_bits=8)
    models_resp = aichat.get_models()
    models_ids = [m["id"] for m in models_resp.body["data"]]

    # 1) unpaid inference, auto-routed by Arrow stub
    prompt = "build a Solana transaction that swaps USDC through FTL"
    unpaid_resp = aichat.post_inference({"prompt": prompt})
    unpaid = unpaid_resp.receipt(SIGNER)

    # 2) micro-PoW paid inference (same prompt, fills payment only)
    body = {"prompt": prompt}
    challenge = micro_pow_challenge("POST", "/v1/inference", body)
    nonce = solve_micro_pow(challenge, bits=8)
    pow_resp = aichat.post_inference(
        body, headers={"X-Holo-MicroPoW": f"{nonce}:8"}
    )
    pow_receipt = pow_resp.receipt(SIGNER)

    # 3) x402 paid inference (fills payment only; verification independent)
    x402_token = aichat.x402.pay("/v1/inference", payer="0xalice", amount="2500")
    x402_resp = aichat.post_inference(body, headers={"X-Holo-X402": x402_token})
    x402_receipt = x402_resp.receipt(SIGNER)

    # 4) model not in manifest is rejected (canonical=False candidate)
    dropped_resp = aichat.post_inference({"prompt": "hi", "model": "qwen-draft-v3"})

    # 5) explicit canonical model pin works
    pinned_resp = aichat.post_inference(
        {"prompt": "pinned call", "model": "qwen-solana-v2"}
    )
    pinned = pinned_resp.receipt(SIGNER)

    # Header tamper check on the x402 receipt
    header = x402_resp.receipt_header
    assert header is not None
    tamper_rejected = False
    try:
        SIGNER.decode(header[:-1] + ("A" if header[-1] != "A" else "B"))
    except ReceiptError:
        tamper_rejected = True
    wrong_key_rejected = False
    try:
        decode_receipt(header, b"wrong-signing-key-0123456789")
    except ReceiptError:
        wrong_key_rejected = True

    # ---- Mock holo-gw x402 RPC gateway ------------------------------------
    x402 = MockX402()
    holo_gw = MockHoloGw(MANIFEST, SIGNER, x402=x402)
    rpc_token = x402.pay("/rpc", payer="0xbob", amount="500")
    rpc_body = {"method": "getSlot", "params": [], "id": 7}
    rpc_headers = {"Idempotency-Key": "demo-rpc-1", "X-Holo-X402": rpc_token}
    rpc_resp = holo_gw.rpc(rpc_body, headers=rpc_headers)
    rpc_receipt = rpc_resp.receipt(SIGNER)
    rpc_replay_resp = holo_gw.rpc(rpc_body, headers=rpc_headers)
    rpc_replay_receipt = rpc_replay_resp.receipt(SIGNER)
    rpc_conflict_resp = holo_gw.rpc(
        {"method": "getBalance", "params": ["other"]},
        headers={"Idempotency-Key": "demo-rpc-1", "X-Holo-X402": rpc_token},
    )
    rpc_token_replay_resp = holo_gw.rpc(
        {"method": "getSlot", "params": []},
        headers={"X-Holo-X402": rpc_token},
    )
    rpc_missing_payment_resp = holo_gw.rpc({"method": "getSlot", "params": []})

    # ---- Payment never affects trust / verification ------------------------
    paid_verified = attach_verification(
        x402_receipt, "verified", f"verify:ftl-sim:slot:{SLOT}"
    )
    unpaid_verified = attach_verification(
        unpaid, "verified", f"verify:ftl-sim:slot:{SLOT}"
    )
    ledger_paid = TrustLedger(alpha=0.5)
    ledger_unpaid = TrustLedger(alpha=0.5)
    unverified_delta_paid = ledger_paid.observe(x402_receipt, expert="qwen-solana-v1")
    unverified_delta_unpaid = ledger_unpaid.observe(unpaid, expert="qwen-solana-v1")
    verified_delta_paid = ledger_paid.observe(paid_verified, expert="qwen-solana-v1")
    verified_delta_unpaid = ledger_unpaid.observe(unpaid_verified, expert="qwen-solana-v1")
    paid_trust_after_verified = ledger_paid.current("qwen-solana-v1")
    unpaid_trust_after_verified = ledger_unpaid.current("qwen-solana-v1")

    paid_but_wrong = attach_verification(
        rpc_receipt, "failed", "verify:ftl-sim:mismatch"
    )
    wrong_delta = ledger_paid.observe(paid_but_wrong, expert="qwen-solana-v1")

    inference_schema = sorted(unpaid.keys())
    rpc_schema = sorted(rpc_receipt.keys())

    checks = {
        "models_only_canonical": models_ids
        == ["qwen-ftl-v1", "qwen-solana-v1", "qwen-solana-v2"]
        and "qwen-draft-v3" not in models_ids,
        "same_schema_inference_and_rpc": inference_schema == rpc_schema,
        "same_header_codec_decodes_both": unpaid["v"] == rpc_receipt["v"]
        == RECEIPT_VERSION
        and unpaid["slot"] == rpc_receipt["slot"] == SLOT
        and unpaid["f"] == rpc_receipt["f"] == F_VERSION,
        "unpaid_inference_allowed": unpaid_resp.status == 200
        and unpaid["payment"] is None,
        "micro_pow_fills_payment_only": pow_resp.status == 200
        and pow_receipt["payment"]["method"] == "micro_pow"
        and pow_receipt["payment"]["challenge"] == challenge
        and pow_receipt["verification"] == unpaid["verification"],
        "x402_fills_payment_only": x402_resp.status == 200
        and x402_receipt["payment"]["method"] == "x402"
        and x402_receipt["verification"] == unpaid["verification"],
        "verification_independent_of_payment": unpaid["verification"]
        == pow_receipt["verification"]
        == x402_receipt["verification"]
        == rpc_receipt["verification"]
        == {"status": "unverified", "ref": None},
        "dropped_model_not_in_manifest": dropped_resp.status == 404
        and dropped_resp.body["error"] == "model_not_in_manifest"
        and dropped_resp.receipt_header is None,
        "pinned_canonical_model_served": pinned_resp.status == 200
        and pinned["kind"] == "inference",
        "receipt_body_binds_response": unpaid["body"] == sha256_hex(unpaid_resp.body)
        and x402_receipt["body"] == sha256_hex(x402_resp.body)
        and rpc_receipt["body"] == sha256_hex(rpc_resp.body),
        "tampered_header_rejected": tamper_rejected,
        "wrong_key_rejected": wrong_key_rejected,
        "single_line_compact_header": all(
            "\n" not in h and h.isascii() and len(h.encode()) <= 1024
            for h in (
                unpaid_resp.receipt_header,
                pow_resp.receipt_header,
                header,
                rpc_resp.receipt_header,
            )
        ),
        "rpc_requires_x402": rpc_missing_payment_resp.status == 402
        and rpc_missing_payment_resp.receipt_header is None,
        "rpc_idempotent_replay_same_receipt": rpc_resp.receipt_header
        == rpc_replay_resp.receipt_header
        and rpc_replay_resp.header("X-Holo-Idempotent-Replay") == "true",
        "rpc_idempotency_no_double_charge": len(x402.charges) == 1,
        "rpc_idempotency_conflict_409": rpc_conflict_resp.status == 409,
        "x402_proof_replay_rejected": rpc_token_replay_resp.status == 402,
        "payment_does_not_move_unverified_trust": unverified_delta_paid
        == unverified_delta_unpaid
        == 0.0,
        "payment_does_not_change_verified_trust": abs(
            verified_delta_paid - verified_delta_unpaid
        )
        < 1e-15
        and abs(paid_trust_after_verified - unpaid_trust_after_verified) < 1e-15
        and len(ledger_paid.training) == len(ledger_unpaid.training) == 1,
        "paid_but_wrong_rejected": wrong_delta < 0.0
        and ledger_paid.rejected[-1]["reason"] == "paid_but_wrong"
        and not training_eligible(paid_but_wrong)
        and training_eligible(paid_verified)
        and verification_is_valid(paid_verified),
    }

    evidence: Dict[str, Any] = {
        "worker": "w20_receipt_headers",
        "rebuild_order": [1, 5],
        "schema": {
            "receipt_version": RECEIPT_VERSION,
            "header_name": HEADER_NAME,
            "header_format": "hr1.<key_id>.<base64url(canonical-json(receipt))>.<base64url(HMAC-SHA256)>",
            "canonical_json": "sorted keys, separators=(',',':'), UTF-8",
            "receipt_fields": inference_schema,
            "f_version": F_VERSION,
            "slot": SLOT,
        },
        "manifest": {
            "slot": SLOT,
            "f": F_VERSION,
            "manifest_digest": digest,
            "all_expert_ids": [e["id"] for e in MANIFEST["experts"]],
            "canonical_expert_ids": [e["id"] for e in canonical],
            "gated_out_ids": [
                e["id"]
                for e in MANIFEST["experts"]
                if e["id"] not in {c["id"] for c in canonical}
            ],
        },
        "aichat_models": {
            "status": models_resp.status,
            "returned_model_ids": models_ids,
            "headers": models_resp.headers,
            "manifest_digest_matches": models_resp.body["manifest_digest"] == digest,
        },
        "aichat_inference": {
            "unpaid": {
                "status": unpaid_resp.status,
                "model": unpaid_resp.body["model"],
                "route": unpaid_resp.body["route"],
                "receipt": unpaid,
                "receipt_header": unpaid_resp.receipt_header,
                "header_bytes": len(unpaid_resp.receipt_header.encode()),
            },
            "micro_pow": {
                "status": pow_resp.status,
                "payment_proof": {"nonce": nonce, "bits": 8, "challenge": challenge},
                "receipt": pow_receipt,
                "receipt_header": pow_resp.receipt_header,
                "header_bytes": len(pow_resp.receipt_header.encode()),
            },
            "x402": {
                "status": x402_resp.status,
                "receipt": x402_receipt,
                "receipt_header": x402_resp.receipt_header,
                "header_bytes": len(x402_resp.receipt_header.encode()),
            },
            "pinned_canonical": {
                "status": pinned_resp.status,
                "model": pinned_resp.body["model"],
                "receipt": pinned,
            },
            "dropped_model": {
                "requested": "qwen-draft-v3",
                "status": dropped_resp.status,
                "body": dropped_resp.body,
                "receipt_header": dropped_resp.receipt_header,
            },
            "tamper_rejected": tamper_rejected,
            "wrong_key_rejected": wrong_key_rejected,
        },
        "holo_gw_rpc": {
            "status": rpc_resp.status,
            "result": rpc_resp.body["result"],
            "receipt": rpc_receipt,
            "receipt_header": rpc_resp.receipt_header,
            "header_bytes": len(rpc_resp.receipt_header.encode()),
            "same_schema_as_inference": inference_schema == rpc_schema,
            "idempotent_replay": {
                "same_receipt_header": rpc_resp.receipt_header
                == rpc_replay_resp.receipt_header,
                "same_receipt": rpc_replay_receipt == rpc_receipt,
                "replayed_header": rpc_replay_resp.header("X-Holo-Idempotent-Replay"),
                "x402_charges_after_replay": len(x402.charges),
            },
            "idempotency_conflict": {
                "status": rpc_conflict_resp.status,
                "body": rpc_conflict_resp.body,
            },
            "x402_token_replay": {
                "status": rpc_token_replay_resp.status,
                "body": rpc_token_replay_resp.body,
            },
            "missing_payment": {
                "status": rpc_missing_payment_resp.status,
                "body": rpc_missing_payment_resp.body,
            },
        },
        "trust_separation": {
            "unverified_paid_delta": unverified_delta_paid,
            "unverified_unpaid_delta": unverified_delta_unpaid,
            "verified_paid_delta": verified_delta_paid,
            "verified_unpaid_delta": verified_delta_unpaid,
            "paid_trust_after_verified": paid_trust_after_verified,
            "unpaid_trust_after_verified": unpaid_trust_after_verified,
            "paid_but_wrong_delta": wrong_delta,
            "ledger_paid_final_trust": ledger_paid.current("qwen-solana-v1"),
            "ledger_unpaid_final_trust": ledger_unpaid.current("qwen-solana-v1"),
            "ledger_paid_training_ids": [r["id"] for r in ledger_paid.training],
            "ledger_paid_rejected": ledger_paid.rejected,
            "paid_but_wrong_training_eligible": training_eligible(paid_but_wrong),
            "verified_paid_training_eligible": training_eligible(paid_verified),
        },
        "checks": checks,
        "all_checks_pass": all(checks.values()),
    }
    return evidence


if __name__ == "__main__":
    evidence = main()
    out = ROOT / "results" / "gateway_receipt_demo.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    failed = [k for k, v in evidence["checks"].items() if not v]
    print(f"wrote {out}")
    print(f"checks: {len(evidence['checks']) - len(failed)}/{len(evidence['checks'])} pass")
    if failed:
        print("FAILED:", failed)
        sys.exit(1)
