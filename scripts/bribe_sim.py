#!/usr/bin/env python
"""Run SPEC §10 item 8 bribe-resistant router simulation (local, offline).

Writes results/bribe_sim.json by default.

Usage:
    /Users/stacc/holoio/.venv/bin/python scripts/bribe_sim.py \
        --out results/bribe_sim.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from swarm.bribe_router import (  # noqa: E402
    DEFAULT_BETA,
    DEFAULT_D,
    DEFAULT_KAPPA,
    DEFAULT_P_AUDIT,
    DEFAULT_W_SLOTS,
    HIGH_VALUE_P_AUDIT,
    run_bribe_simulation,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Offline §10 item 8 honest vs bribed node simulation"
    )
    parser.add_argument(
        "--out", default=str(ROOT / "results" / "bribe_sim.json")
    )
    parser.add_argument("--seeds", type=int, default=100)
    parser.add_argument("--n-receipts", type=int, default=20000)
    parser.add_argument("--honest-seeds", type=int, default=100)
    parser.add_argument("--honest-n-receipts", type=int, default=2000)
    parser.add_argument("--p-audit", type=float, default=DEFAULT_P_AUDIT)
    parser.add_argument(
        "--high-value-p-audit", type=float, default=HIGH_VALUE_P_AUDIT
    )
    parser.add_argument("--cheat-fraction", type=float, default=0.05)
    parser.add_argument("--anchor-window-slots", type=int, default=150)
    parser.add_argument("--w-slots", type=int, default=DEFAULT_W_SLOTS)
    parser.add_argument("--d-slots", type=int, default=DEFAULT_D)
    parser.add_argument("--beta", type=float, default=DEFAULT_BETA)
    args = parser.parse_args()

    result = run_bribe_simulation(
        seeds=args.seeds,
        n_receipts=args.n_receipts,
        p_audit=args.p_audit,
        high_value_p_audit=args.high_value_p_audit,
        cheat_fraction=args.cheat_fraction,
        honest_seeds=args.honest_seeds,
        honest_n_receipts=args.honest_n_receipts,
        anchor_window_slots=args.anchor_window_slots,
        W_slots=args.w_slots,
        D=args.d_slots,
        beta=args.beta,
    )
    out_path = Path(args.out)
    if not out_path.is_absolute():
        out_path = ROOT / out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")

    summary = {
        "schema": result["schema"],
        "all_checks_true": result["all_checks_true"],
        "failed_checks": [
            k for k, v in result["checks"].items() if not v
        ],
        "expected_catch_count": result["expected_catch_count"],
        "bribed_mean_catches": result["bribed"]["mean_catches"],
        "bribed_detected_rate": result["bribed"]["detected_rate"],
        "bribed_all_slashed": result["bribed"]["all_slashed"],
        "honest_slashes": result["honest"]["slashes"],
        "honest_seeds": result["honest"]["seeds"],
        "offline_simulation": result["params"]["offline_simulation"],
        "gate_status": result["gate_status"],
        "wrote": str(out_path),
    }
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0 if result["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
