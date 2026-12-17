#!/usr/bin/env python3
"""Closed-loop anti-collapse simulation (SPEC section 8).

Agents echo each other -> diversity metrics decline -> stop-training gate fires.
Injecting held-out outside evidence restores metrics and clears the gate.

Usage:
    python scripts/collapse_sim.py [--out results/collapse_sim.json]
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from swarm.diversity import DEFAULT_THRESHOLDS, simulate_collapse  # noqa: E402


def _fmt_row(label: str, m: dict, allowed: bool) -> str:
    return (
        f"{label:12s} n={m['n']:2d} cos={m['mean_pairwise_cosine']:5.3f} "
        f"rank={m['effective_rank']:5.2f} ent={m['semantic_entropy']:5.3f} "
        f"dup={m['duplicate_rate']:4.2f} bi={m['bigram_novelty']:4.2f} "
        f"tri={m['trigram_novelty']:4.2f} train={'YES' if allowed else 'NO'}"
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="HoloIO Swarm anti-collapse simulation")
    ap.add_argument("--out", default=str(ROOT / "results" / "collapse_sim.json"))
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--n-agents", type=int, default=10)
    ap.add_argument("--echo-rounds", type=int, default=6)
    ap.add_argument("--external-ref-n", type=int, default=36)
    ap.add_argument("--pools", default="", help="comma-separated pool names (default: all)")
    args = ap.parse_args(argv)

    pool_names = [p.strip() for p in args.pools.split(",") if p.strip()] or None
    result = simulate_collapse(
        seed=args.seed,
        pool_names=pool_names,
        n_agents=args.n_agents,
        echo_rounds=args.echo_rounds,
        external_ref_n=args.external_ref_n,
    )

    out_path = pathlib.Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, indent=2) + "\n")

    print(f"anti-collapse simulation seed={args.seed} thresholds={DEFAULT_THRESHOLDS}")
    for name, pool in result["pools"].items():
        print(f"\n== pool: {name} (trigger_round={pool['trigger_round']}) ==")
        for rnd in pool["rounds"]:
            label = f"{rnd['phase']}:{rnd['round']}"
            print(_fmt_row(label, rnd["metrics"], rnd["train_allowed"]))
        print(f"pool all_checks={pool['all_checks']}")
    bad = [k for k, v in result["checks"].items() if not v]
    print(f"\nall_checks={result['all_checks']} ({len(result['checks']) - len(bad)}/{len(result['checks'])} passed)")
    if bad:
        print("FAILED CHECKS: " + ", ".join(bad))
    print(f"wrote {out_path}")
    return 0 if result["all_checks"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
