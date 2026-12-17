#!/usr/bin/env python3
"""Simulate scoped realtime bonding-curve charges (global/base/variant/node)."""
import json, pathlib, sys
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from swarm.realtime_pricing import (ScopedPricingProfile, RateScope, scoped_use, pricing_trace,
                                    effective_price_micro_usd, best_value_choice)

def main():
    profile = ScopedPricingProfile(
        floor_micro_usd=100, base_micro_usd=1000, ceiling_micro_usd=50000,
        scopes={
            "global": RateScope(bump_bps=50, half_life_seconds=180, ceiling_bps=15000),
            "base": RateScope(bump_bps=100, half_life_seconds=120, ceiling_bps=20000),
            "variant": RateScope(bump_bps=300, half_life_seconds=60, ceiling_bps=30000),
            "node": RateScope(bump_bps=700, half_life_seconds=30, ceiling_bps=50000),
        },
    )
    ev = {}
    timeline = []
    uses = [(0, ["global"]), (5, ["global", "base"]), (10, ["global", "base", "variant", "node"]),
            (20, ["node"]), (30, ["variant"]), (45, ["global", "base", "variant", "node"])]
    for ts, scopes in uses:
        ev = scoped_use(ev, scopes, ts)
        tr = pricing_trace(profile, 1000, ev, ts)
        timeline.append({"t": ts, "use": scopes, **{k: tr[k] for k in ("price_micro_usd", "raw_price_micro_usd")},
                         "surges_bps": {k: v["surge_bps"] for k, v in tr["scopes"].items()}})
    decay = []
    for t in (60, 90, 120, 180, 300, 600, 1800):
        tr = pricing_trace(profile, 1000, ev, t)
        decay.append({"t": t, "price_micro_usd": tr["price_micro_usd"],
                      "surges_bps": {k: v["surge_bps"] for k, v in tr["scopes"].items()}})
    choices = best_value_choice([
        {"id": "qwen4/node-a/coding", "arrow_score": 0.91, "trust": 1.0, "price_micro_usd": effective_price_micro_usd(profile, 1000, ev, 45)},
        {"id": "qwen3.5/node-b/coding", "arrow_score": 0.82, "trust": 1.0, "price_micro_usd": 1200},
        {"id": "qwen4/node-c/coding", "arrow_score": 0.95, "trust": 1.0, "price_micro_usd": 2400},
    ])
    out = {"schema": "holoio/realtime_pricing_sim/1", "profile": {
        "floor_micro_usd": profile.floor_micro_usd, "base_micro_usd": profile.base_micro_usd,
        "ceiling_micro_usd": profile.ceiling_micro_usd,
        "scopes": {k: {"bump_bps": v.bump_bps, "half_life_seconds": v.half_life_seconds, "ceiling_bps": v.ceiling_bps}
                   for k, v in profile.scopes.items()}},
        "timeline": timeline, "decay": decay, "best_value_choice": choices,
        "note": "Deterministic integer micro-USD; independent rates for global/base/variant/node; on-use bump, exponential decay, floor/ceiling clamp."}
    outpath = ROOT / "results" / "realtime_pricing_sim.json"
    outpath.write_text(json.dumps(out, indent=1))
    print(json.dumps({"wrote": str(outpath), "uses": timeline, "decay": decay, "choice": choices["id"]}, indent=1))

if __name__ == "__main__":
    main()
