#!/usr/bin/env python
"""Run synthetic slot router benchmark + batched grouped matmul correctness check.

Usage:
    /Users/stacc/holoio/.venv/bin/python scripts/router_bench.py \
        --out results/router_bench.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from swarm.router import (  # noqa: E402
    apply_lora_grouped,
    apply_lora_sequential,
    run_synthetic_benchmark,
)


def grouped_correctness_trials() -> dict:
    """Compare grouped vs sequential application across random shapes/weights."""
    max_abs_diff = 0.0
    total_tokens = 0
    trials = 0
    for seed in range(10):
        rng = np.random.default_rng(1000 + seed)
        N = int(rng.integers(1, 65))
        d_in = int(rng.integers(2, 17))
        d_out = int(rng.integers(1, 10))
        E = int(rng.integers(1, 8))
        ranks = [int(rng.integers(1, 6)) for _ in range(E)]
        X = rng.normal(size=(N, d_in))
        A = [rng.normal(size=(r, d_in)) for r in ranks]
        B = [rng.normal(size=(d_out, r)) for r in ranks]
        base = rng.normal(size=(N, d_out))
        W = np.zeros((N, E))
        for n in range(N):
            k = int(rng.integers(1, min(3, E) + 1))
            ids = rng.choice(E, size=k, replace=False)
            w = rng.uniform(0.05, 1.0, size=k)
            W[n, ids] = w / w.sum()
        grouped = apply_lora_grouped(X, W, A, B, base_out=base)
        seq = apply_lora_sequential(X, W, A, B, base_out=base)
        diff = float(np.max(np.abs(grouped - seq)))
        max_abs_diff = max(max_abs_diff, diff)
        total_tokens += N
        trials += 1
    return {
        "trials": trials,
        "total_tokens": total_tokens,
        "max_abs_diff_grouped_vs_sequential": max_abs_diff,
        "allclose_atol_1e-10": bool(max_abs_diff <= 1e-10),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(ROOT / "results" / "router_bench.json"))
    args = parser.parse_args()

    result = run_synthetic_benchmark()
    result["batched_grouped_correctness"] = grouped_correctness_trials()
    result["numpy_version"] = np.__version__

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps(result, indent=2, sort_keys=True))
    print(f"\nwrote {out_path}")


if __name__ == "__main__":
    main()
