# Realtime bonding-curve charges (global / base / variant / node)

Implemented in `swarm/realtime_pricing.py` and tested in `tests/test_realtime_pricing.py`.
Simulation evidence: `results/realtime_pricing_sim.json` (`scripts/realtime_pricing_sim.py`).

## Rule

Each domain has price bounds `[floor, ceiling]` and an operator/base quote `base` (micro-USD).
Four independent surge scopes can each be configured with their own bump, half-life and ceiling:

| Scope | Meaning | Example bump | Example half-life | Example ceiling |
|---|---|---:|---:|---:|
| `global` | whole network demand | 50 bps | 180 s | 15000 bps |
| `base` | base model (e.g. Qwen3.5-0.8B vs Qwen4-35B-A3B) | 100 bps | 120 s | 20000 bps |
| `variant` | category/adapter (e.g. coding, legal) | 300 bps | 60 s | 30000 bps |
| `node` | serving node/operator | 700 bps | 30 s | 50000 bps |

Every paid use appends `(timestamp, units)` to the relevant scope event lists (a bump). Between
uses the bump decays smoothly by exponential half-life:

```
decayed_bump_bps(scope, t) = sum_i bump_bps * units_i * 0.5 ** ((t - ts_i) / half_life_s)
surge_bps(scope, t)        = min(ceiling_bps, 10000 + decayed_bump_bps)
price(t)                   = clamp(base * prod(surge_bps(scope, t)) / 10000**n, floor, ceiling)
```

- All arithmetic is deterministic fixed-point Q32 integer micro-USD; every node computes the same
  quote from the same event list and timestamp.
- On use: price bumps immediately.
- Over time: bump decays exponentially (smooth reduction).
- Bounds: operator quote below the domain floor clamps up to the floor; congested surge clamps at
  the ceiling.
- Different scopes can have completely different rates/half-lives/ceilings.
- Routing value: `arrow_score * trust / effective_price_micro_usd` (ties break by id). Buying
  routing weight is not a field in the pricing model.

## CLI

```bash
holo price quote --uses 1 --age 0
holo price quote --uses 3 --age 30 --json
holo price simulate
```

## Live status (honest)

- Module + tests + simulation are implemented and passing.
- Live billing today still charges flat 2 credits ($0.0001) per aichat reply.
- Wiring the scoped curves into live x402/aichat billing is a remaining item.
