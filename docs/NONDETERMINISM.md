# Nondeterminism handling (CN5)

Live holo/cairn/1 flow accepts verifier score cairns with `eval_set_hash` and `tolerance_band`; `holo_cairn.manifest_from_cairns` and registry `/holoio/v1/cairns/state` compute:
- distinct verifier keys (k verifiers)
- median score over distinct verifier keys
- eval_set_hashes set
- tolerance_band_max and per-verifier within_tolerance checks (`abs(score - median) <= band`)
- verify_details per verifier hash/key/score/eval_set_hash/tolerance_band/within_tolerance
- verified_unconfirmed status remains canonical=false until staked verifiers exist.

Live reference-kernel logit challenge: POST /holoio/v1/onnx/challenge derives prompt from finalized slot blockhash, runs pinned ONNX artifact sha256 a360f456..., returns hr1-signed top-k logits at layers 2/4/6; POST /holoio/v1/onnx/challenge/verify recomputes and matches.

`scripts/conformance_cn5_nondeterminism.py` -> `results/cn5_nondeterminism_conformance.json`:
- claim+result+3 distinct verifier verify posts accepted over holo/cairn/1 with pow_bits_required=0
- live state median 0.94, verifier_count 3, eval_set_hashes match, tolerance_band_max 0.05, tolerance_ok true
- per-verifier details present with scores 0.90/0.94/0.98 and within_tolerance true
- live ONNX challenge + verify match and receipts valid
