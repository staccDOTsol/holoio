# W08 RESULT — verified-traffic specialist pipeline

- **Item:** W08 | section 23 | priority high
- **Title:** Wave2 verified-traffic specialist pipeline: verified-only gating (payment ignored), drop unverified/failed/paid-wrong/opt-out/base-mismatch/duplicate/malformed, deterministic disjoint split, LoRA train/eval, Arrow fingerprints, offline CBOR Merkle route trace
- **Proposed status:** **partial** (maximally advanced locally; still honestly blocked on assigned outside-verifier traffic and live route-trace deploy)

## Why partial (not pass, not blocked)

The entire W08 pipeline is now implemented and reproducibly evidenced in this
worker directory (the w49 code was absent from the template/main tree; only the
old evidence JSON/docs were present on GitHub). All mechanics pass with real
NumPy gradients and real cryptographic verification:

- Verified-only gate: 1440 synthetic fixture rows -> 1200 kept; dropped
  unverified 60, failed 60, paid-but-wrong 90 (`paid_but_wrong_in_train=0`),
  opt-out 30, base mismatch 30, duplicate 30, malformed 30; 180 receipt-format
  + 1020 example-format kept; 300 kept rows had payment metadata (stripped to
  `payment_present` only); PII email 2 / phone 2 redacted.
- Deterministic disjoint split: 960 train / 240 held-out, 32/8 per domain,
  30 domains, disjoint hashes.
- Real NumPy LoRA train/eval on TinyByteLM: 30/30 demo specialists improved
  held-out CE loss, 30/30 eval gates passed, max canary drift 0.003156 and
  max reference-probe drift 0.002546 (<0.02).
- Arrow fingerprints: 30 unique QR/SVD prototypes (dim 48), canonical sign,
  deterministic hash.
- Offline CBOR Merkle route trace: 30 experts / 15 families / 16 leaves,
  `offline_replayable=true`, Merkle proof + leaf-0 audit + independent replay
  all true (`ab1e334e...116efa`). `live_deployed=false` honestly.
- **New real-network evidence:** live probe fetched 5 real public `holo-gw`
  Ed25519 receipts from `POST https://rpc.holosol.xyz/holoio/ladder/specialist`.
  5/5 Ed25519 signatures verified against the pinned key, 5/5 exact response
  body SHA-256 verified, 5/5 D07 `trace_root` verified. The signed
  `verification.status` on all 5 is `unverified` (no assigned outside
  verifier), and the verified-only gate kept 0 / dropped unverified 5 — so no
  live traffic was falsely trained on.

Remaining blocker for full pass: SPEC AC1 requires `verified` to mean an
assigned outside verifier (not owner, graph distance >=2) with a non-empty
verify ref, and the route trace would need to be embedded/served by live
production routing. Neither exists in this environment. `real_score=false`,
`real_verified_holosol_traffic_available=false`, `real_weights_available=false`
remain honest.

## Files changed / added

- `swarm/verified_traffic.py` (new) — gate, split, train/eval wrapper, Arrow
  fingerprint, offline CBOR Merkle route trace + replay, synthetic fixture
  generator, JSONL/capture-slice loader, live hr1 Ed25519 receipt verifier and
  public probe.
- `scripts/train_specialists_verified_traffic.py` (new) — end-to-end pipeline
  CLI + optional `--live-probe`.
- `scripts/verify_w08_evidence.py` (new) — offline evidence replay checker
  (route trace + all saved live receipt bytes).
- `tests/test_specialists_verified_traffic.py` (new) — 11 unittest tests.
- `swarm/__init__.py`, `swarm/ingest.py`, `swarm/router.py`,
  `swarm/real_receipt.py`, `swarm/global_hop_trace.py` (vendored from
  `github.com/staccDOTsol/holoio` main; read-only sibling modules used by the
  pipeline).
- `docs/SPECIALISTS_VERIFIED_TRAFFIC.md` and
  `inputs/wave2/w49/SPECIALISTS_VERIFIED_TRAFFIC.md` (updated).
- `inputs/wave2/w49/specialists_verified_traffic.json` (regenerated evidence,
  `all_checks_true=true`).
- `inputs/wave2/w49/synthetic_verified_traffic.jsonl` (generated 1440-row
  synthetic fixture, explicitly marked synthetic, `_meta.opt_in=true`).
- `results/w08/specialists_verified_traffic_adapters/*.npz` (30 trained demo
  adapters).
- `results/w08/live_receipt_probe.json` (5 real public receipts with headers and
  base64 response bodies).
- `results/w08/evidence_replay_check.json` (offline replay verification).

## Commands run

```bash
/root/holoio/.venv/bin/python -m unittest tests.test_specialists_verified_traffic -v
/root/holoio/.venv/bin/python scripts/train_specialists_verified_traffic.py \
  --out inputs/wave2/w49/specialists_verified_traffic.json \
  --adapters-dir results/w08/specialists_verified_traffic_adapters \
  --write-synthetic inputs/wave2/w49/synthetic_verified_traffic.jsonl \
  --live-probe --live-probe-n 5 --live-probe-out results/w08/live_receipt_probe.json
/root/holoio/.venv/bin/python scripts/verify_w08_evidence.py \
  --evidence inputs/wave2/w49/specialists_verified_traffic.json \
  --out results/w08/evidence_replay_check.json
```

## Test counts

- `tests.test_specialists_verified_traffic`: **11 tests, 11 OK** (unittest).
- Pipeline evidence `checks`: **30/30 true**; `all_checks_true=true`.
- Offline evidence replay check: **15/15 checks true**.

## Evidence paths

- `inputs/wave2/w49/specialists_verified_traffic.json` — main evidence.
- `results/w08/live_receipt_probe.json` — live probe raw receipts.
- `results/w08/evidence_replay_check.json` — offline replay check.
- `results/w08/specialists_verified_traffic_adapters/` — 30 adapters.
- `docs/SPECIALISTS_VERIFIED_TRAFFIC.md`.

## Live vs local/sim distinction

- **Real network (live observation, not deployment):** 5 public
  `rpc.holosol.xyz/holoio/ladder/specialist` calls and their holo-gw Ed25519
  receipts were fetched and cryptographically verified (sig + response body +
  trace_root). They were correctly rejected by the gate because their signed
  verification status is `unverified`.
- **Local/synthetic:** the 30-specialist training, split, fingerprints and
  route trace use the deterministic 1440-row synthetic fixture and the tiny
  `TinyByteLM` demo model (`synthetic_demo=true`, `synthetic_traffic=true`,
  `synthetic_model=true`, `real_score=false`).
- **Not deployed:** no live server was changed; `route_trace.live_deployed=false`;
  no live verified-route lookups or Merkle trace endpoints exist.

## Remaining gap

1. Real verified Holosol traffic with a non-empty assigned-outside-verifier
   `ref` (SPEC AC1); until then `real_verified_holosol_traffic_available=false`
   and L03 remains open.
2. Real Qwen3.5-0.8B / Qwen4-35B-A3B base weights/adapters and Qwen eval in
   this Linux venv (no MLX/torch/transformers; `real_weights_available=false`).
3. Live route-trace integration: embed this CBOR Merkle trace root/leaf lookup
   in production signed receipts and serving logs (D07 currently has the flat
   `trace_root` only).
