# Realtime bonding-curve charges (global / base / variant / node)

Implemented in `swarm/realtime_pricing.py` and tested in `tests/test_realtime_pricing.py`.
Simulation evidence: `results/realtime_pricing_sim.json` (`scripts/realtime_pricing_sim.py`).

## Rule

Each domain has price bounds `[floor, ceiling]` and an operator/base quote `base` (micro-USD).
Four independent surge scopes can each be configured with their own bump, half-life and ceiling:

| Scope | Meaning | Example bump | Example half-life | Example ceiling |
|---|---|---:|---:|---:|
| `global` | whole network demand | 150 bps | 180 s | 15000 bps |
| `base` | base model (e.g. Qwen3.5-0.8B vs Qwen4-35B-A3B) | 400 bps | 120 s | 20000 bps |
| `variant` | category/adapter (e.g. coding, legal) | 1000 bps | 60 s | 30000 bps |
| `node` | serving node/operator | 2500 bps | 30 s | 50000 bps |

Every paid use appends `(timestamp, units)` to the relevant scope event lists (a bump). Each
use **multiplies** the scope multiplier by `(1 + bump_bps/10000)` (compounding), and between uses
the excess above 1.0 decays smoothly by exponential half-life toward 1.0:

```
m(scope, t) = compounding product of (1 + bump_bps/10000) per use, with excess decayed as 0.5 ** (age / half_life_s)
surge_bps(scope, t) = 10000 * clamp(m, 1.0, ceiling_bps/10000)
price(t)            = clamp(base * prod(m(scope, t)), floor, ceiling)
```

Bump is a multiplier in bps (not a flat USD add); repeated uses compound.

- All arithmetic is deterministic fixed-point Q32 integer micro-USD; every node computes the same
  quote from the same event list and timestamp.
- On use: price multiplies by (1 + bump_bps/10000) immediately (compounds).
- Over time: bump decays exponentially (smooth reduction).
- Bounds: operator quote below the domain floor clamps up to the floor; congested surge clamps at
  the ceiling.
- Different scopes can have completely different rates/half-lives/ceilings.
- Routing value: `arrow_score * trust / effective_price_micro_usd` (ties break by id). Buying
  routing weight is not a field in the pricing model.

## Sub-credit quotes and rounding

- 1 credit = 50 micro-USD ($0.00005); $1 = 20,000 credits = 1,000,000 micro-USD.
- Quotes are rounded half-up to the nearest whole micro-USD and debited **exactly** in
  micro-USD (`debit_micro_usd`). Sub-1-credit quotes (e.g. 12 micro-USD = 0.24 credits)
  are allowed and not rounded up to a whole credit; that would overcharge up to 49
  micro-USD per call. Balances/top-ups stay in integer credits -> exact micro-USD.
- Optional per-domain `min_charge_micro_usd` / `max_charge_micro_usd` bounds apply before
  debit; default min is 0.

## CLI

```bash
holo price quote --uses 1 --age 0
holo price quote --uses 3 --age 30 --json
holo price simulate
```

## Live status (honest)

- Module + tests + simulation are implemented and passing.
- Live billing (deployed 2026-12-17) derives chargeCredits from the live scoped curve quote on all paid chat paths (graph chat, specialist, helper, OpenAI/Anthropic/OpenRouter/MCP/bridge): `chargeCredits = max(1, floor((effective_price_micro_usd + 25) / 50))` (1 credit = 50 micro-USD, half-up whole credit). HoloSol ChatBilling consumes costCredits; paid calls write paid obligations that feed the curve; exact quote micro-USD exposed in X-Holoio-Price-* headers and receipts.
- Live curve parameters (holoio-pricing/1): base 100 micro-USD (2 credits at idle), floor 2, ceiling 5000 micro-USD; scopes global 150 bps/180s, base 400 bps/120s, variant 1000 bps/60s, node 2500 bps/30s. One fresh paid call raises quote to 145 micro-USD (2.90 cr) -> 3 credits; 2 recent calls 208 -> 4 credits; 5 recent calls 585 -> 12 credits; 10 recent calls 2028 -> 41 credits. Simulation: results/bonding_curve_credit_pricing.json. Live endpoint verified: https://rpc.holosol.xyz/holoio/v1/pricing.
