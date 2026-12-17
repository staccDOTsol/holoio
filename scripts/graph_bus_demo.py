#!/usr/bin/env python3
"""Run the REBUILD v2 step-2 graph-bus demo and write results/graph_bus_demo.json.

Usage: python scripts/graph_bus_demo.py [--legacy-bits N] [--out PATH]
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from swarm.graph_bus import run_demo  # noqa: E402

DEFAULT_OUT = ROOT / "results" / "graph_bus_demo.json"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="graph-bus demo (REBUILD v2 step 2)")
    parser.add_argument("--legacy-bits", type=int, default=20, help="PoW bits for pre-schema legacy posts")
    parser.add_argument("--out", type=pathlib.Path, default=DEFAULT_OUT, help="output JSON path")
    args = parser.parse_args(argv)

    result = run_demo(legacy_bits=args.legacy_bits)
    out = args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    checks = result["checks"]
    passed = sum(1 for v in checks.values() if v)
    for name, ok in checks.items():
        print(f"[{'PASS' if ok else 'FAIL'}] {name}")
    print(f"ALL CHECKS TRUE: {result['all_checks_true']} ({passed}/{len(checks)})")
    print(f"wrote {out}")
    return 0 if result["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
