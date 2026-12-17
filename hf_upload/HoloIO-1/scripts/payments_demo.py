#!/usr/bin/env python3
"""Deterministic payments demo for w16_payment_split (SPEC sections 0 and 6).

Runs the two-expert + lineage + one-bad-receipt scenario from
`swarm/payments.py` and writes machine-readable evidence to
`results/payments_demo.json`.

Scenario:
  experts exp-b (parent exp-a) and exp-a (parent owner-root)
  royalties exp-b -> exp-a 600 bps, exp-a -> owner-root 250 bps, chain cap 800 bps
  call-1  good, 7:3 split, 1-sat remainder to exp-a, 2nd-hop royalty capped
  retry   idempotent replay of call-1 under the same key (one charge)
  call-2  good, 1:1 split, exp-a capped at 500 sats (overflow -> treasury)
  call-bad paid-but-wrong: 6,000,050 sats, verification failed -> demand only,
           never training-eligible, trust decreases
  rejects nonce replay, tx replay, expired challenge, idempotency conflict

Run:
    /Users/stacc/holoio/.venv/bin/python scripts/payments_demo.py \
        --out results/payments_demo.json
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from swarm.payments import canonical_json, run_scenario  # noqa: E402

DEFAULT_OUT = ROOT / "results" / "payments_demo.json"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="HoloIO-Swarm payments demo (deterministic mock)")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="output JSON path")
    args = parser.parse_args(argv)

    result = run_scenario()
    out_path = pathlib.Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # Canonical-ish, deterministic serialization (stable key order, trailing newline).
    out_path.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    summary = result["summary"]
    print(f"wrote {out_path}")
    print(f"all_checks_pass={summary['all_checks_pass']} ({len(result['checks'])} checks)")
    print(
        f"calls_settled={summary['calls_settled']} total_paid_sats={summary['total_paid_sats']} "
        f"bad_receipt_paid_sats={summary['bad_receipt_paid_sats']}"
    )
    print(
        f"bad_receipt_in_training={summary['bad_receipt_in_training']} "
        f"training_receipt_count={summary['training_receipt_count']}"
    )
    print(f"final_trust={canonical_json(summary['final_trust'])}")
    print(
        f"royalty_chain_capped={summary['royalty_chain_capped_from_bps']}bps"
        f"->{summary['royalty_chain_capped_to_bps']}bps "
        f"treasury_sats_call_2={summary['treasury_sats_call_2']}"
    )
    return 0 if summary["all_checks_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
