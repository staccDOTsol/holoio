# Verified-traffic specialist pipeline (w49; SPEC audit L03)

## What is implemented

`swarm/verified_traffic.py` + `scripts/train_specialists_verified_traffic.py` implement,
with real NumPy training and receipt/schema gating:

1. **Verify gate** (`gate_records`):
   - example records: kept only when `verification.passed is True` (strict bool), or
     `verification.status == "verified"` with a non-empty `ref`;
   - receipt records (`receipt` field): validated by `swarm.real_receipt.validate_receipt`
     and kept only when `verification.status == "verified"` (`training_eligible`);
   - payment is never a truth gate: paid-but-failed, paid-but-unverified and
     failed-receipt-with-payment are dropped and counted in `paid_but_wrong_dropped`;
   - opt-out (`opt_in: false`) and base-hash mismatch records are dropped;
   - verified records are deduped by content hash, malformed rows dropped, PII stripped;
   - kept records store only `payment_present: bool`, never the payment payload.
   - dataset-level opt-in is required for `--in` files (`_meta.opt_in` or `--opt-in`).
2. **Split** (`split_by_domain`): deterministic content-SHA256 80/20 held-out split
   per domain, asserted disjoint.
3. **Train** (`train_one_specialist`): real rank-r LoRA on `swarm.ingest.TinyByteLM`
   with NumPy gradients; base model frozen; adapter `.npz` saved and hash-verified
   by `swarm.ingest.load_adapter`.
4. **Eval**: held-out CE loss, token accuracy, canary/drift probes via
   `swarm.ingest.evaluate_adapter` with `max_drift=0.02`.
5. **Fingerprint**: Arrow prototype = top right singular vector of `B @ A`
   (QR/SVD per SPEC section 2), canonical sign, SHA-256 of float64 vector.
6. **Offline route trace**: CBOR deterministic leaves + Merkle root over the
   trained specialist fingerprints via `swarm.global_hop_trace`; leaf0 proof,
   audit and independent route recomputation are checked.

## Honesty boundary (read first)

- **Synthetic demo, not real score.** `synthetic_demo=true`, `synthetic_traffic=true`,
  `synthetic_model=true`, `real_score=false`. The default run generates 30 synthetic
  specialists (15 categories x 2 pool labels) with deterministic synthetic answers.
- **Real inputs absent in this worker template:** `swarm/holoio_lora.py`,
  `swarm/receipt.py`, `docs/ARROW_LIVE.md`, the 30 live specialist adapters/results,
  and real verified Holosol capture slices were not present. Available sibling
  modules were vendored read-only: `swarm/ingest.py` (w2_ingest),
  `swarm/real_receipt.py` (w41_real_receipt, used as receipt codec equivalent),
  `swarm/global_hop_trace.py` (w35_global_hop_trace).
- **Live route trace gap not closed here.** `route_trace.live_deployed=false`.
  The offline trace shows the exact replay structure a live gateway would need:
  receipt fields `manifest_slot`/`f_version`/`seed`/`trace_root`, a trace lookup
  endpoint serving opened CBOR leaves/proofs, and an auditor recomputing
  `route(slot, prompt, seed, manifest)` plus the Merkle root. Wiring this into the
  live production serving path remains separate work.

## Integration points for live traffic

To train from real verified Holosol traffic instead of synthetic records:

1. Export verified, opted-in capture slices or receipt records with `prompt`,
   `completion`, `domain`, `base_hash`, `opt_in: true`, and `receipt` or
   `verification` passing (see `load_records` in the script).
2. Run:
   ```bash
   /root/holoio/.venv/bin/python scripts/train_specialists_verified_traffic.py \
     --in verified_traffic.jsonl --opt-in \
     --out results/specialists_verified_traffic.json
   ```
3. To score the real 30 Qwen specialists, replace the tiny demo LM training/eval
   section with the real base/model adapters and re-run on a fresh held-out slot
   range; do not reuse the synthetic demo numbers as a real score.
