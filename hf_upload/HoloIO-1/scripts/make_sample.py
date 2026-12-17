#!/usr/bin/env python3
"""Generate the deterministic sample solana-idl dataset used by the CLI demo/tests.

Includes verified rows, a duplicate, paid-but-wrong, paid-only, unverified,
PII-carrying (verified, to be redacted), opted-out and malformed rows so one
dataset exercises every validate/verify path.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from swarm import ingest as ing  # noqa: E402

NAMES = [
    "transfer",
    "initialize",
    "mint_to",
    "burn",
    "approve",
    "close_account",
    "create_account",
    "set_authority",
    "update_metadata",
    "stake",
    "unstake",
    "withdraw",
    "deposit",
    "swap",
    "route",
    "freeze",
    "thaw",
    "delegate",
    "revoke",
    "verify",
]


def rows():
    for i, nm in enumerate(NAMES):
        for k in range(2):
            prompt = f"solana-idl instruction {i}{k}: generate account struct for {nm}"
            completion = (
                '{"name":"%s","accounts":["from","to","authority","payer"],'
                '"args":[{"name":"amount","type":"u64"}]}' % nm
            )
            yield {
                "prompt": prompt,
                "completion": completion,
                "verification": {
                    "passed": True,
                    "checker": "solana-idl-schema",
                    "slot": 9000 + i * 2 + k,
                    "receipt": hashlib.sha256(f"{prompt}|{completion}".encode()).hexdigest()[:16],
                },
                "slot": 9000 + i * 2 + k,
            }


def build() -> dict:
    exs = list(rows())
    first = exs[0]
    out_rows = list(exs)
    # duplicate (same prompt+completion after PII strip)
    out_rows.append(dict(first))
    # paid-but-wrong: paid, verification failed -> must never enter training
    out_rows.append(
        {
            "prompt": "solana-idl instruction paid: wrong schema",
            "completion": '{"name":"paid_wrong","accounts":[]}',
            "payment": {"amount_lamports": 100000, "tx": "mock_paid_tx_1"},
            "verification": {"passed": False, "checker": "solana-idl-schema", "reason": "missing_args"},
            "slot": 9100,
        }
    )
    # paid only, no verification field at all
    out_rows.append(
        {
            "prompt": "solana-idl instruction paid-only",
            "completion": '{"name":"paid_only","accounts":[]}',
            "payment": {"amount_lamports": 50000, "tx": "mock_paid_tx_2"},
            "slot": 9101,
        }
    )
    # unverified
    out_rows.append(
        {
            "prompt": "solana-idl instruction unverified",
            "completion": '{"name":"unverified","accounts":[]}',
            "slot": 9102,
        }
    )
    # verified example containing PII (must be redacted before training)
    out_rows.append(
        {
            "prompt": "solana-idl instruction contact: alice@example.com build mint authority",
            "completion": '{"name":"mint_authority","contact":"+1 415-555-0123","args":[{"name":"amount","type":"u64"}]}',
            "verification": {"passed": True, "checker": "solana-idl-schema", "slot": 9103},
            "slot": 9103,
        }
    )
    # opted out example -> dropped
    out_rows.append(
        {
            "prompt": "solana-idl instruction opted-out",
            "completion": '{"name":"opt_out","accounts":[]}',
            "verification": {"passed": True, "checker": "solana-idl-schema", "slot": 9104},
            "opt_in": False,
            "slot": 9104,
        }
    )
    # malformed row -> counted, dropped
    out_rows.append({"prompt": "missing completion field", "slot": 9105})
    out_rows.append("not-an-object")

    meta = {
        "_meta": {
            "opt_in": True,
            "base_hash": ing.DEMO_BASE_HASH,
            "domain": "solana-idl",
            "license": "CC-BY-4.0",
            "note": "synthetic fixture for HoloIO Swarm ingestion demo; no real user data",
        }
    }
    return {"meta": meta, "rows": out_rows}


def main() -> None:
    data = build()
    out = ROOT / "examples" / "sample_solana_idl.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(data["meta"], sort_keys=True)]
    lines += [json.dumps(r, sort_keys=True) for r in data["rows"]]
    out.write_text("\n".join(lines) + "\n")
    print(f"wrote {out} rows={len(data['rows'])} base_hash={ing.DEMO_BASE_HASH}")


if __name__ == "__main__":
    main()
