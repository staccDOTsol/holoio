# Routed-call receipt fields (D07)

`make_receipt_header` in `scripts/holoio_openai_adapter.py` now embeds in every hr1 receipt:
- `manifest_slot`: live manifest slot fetched from `/holoio/v1/manifest` (cached 60s; default 482468394)
- `f_version` and `f`: `holo-f/1`
- `seed`: caller request `seed` when provided, else deterministic `int(input_sha[:8], 16)`
- `trace_root`: `sha256(canonical_json({"f","input_sha","manifest_slot","model_sha","output_sha","seed","slot"}))`

All fields are inside the Ed25519-signed receipt payload. Thread-local billing/seed state is reset at the start of every GET/POST/DELETE handler to prevent cross-request leakage in reused worker threads.
Evidence: results/d07_receipt_fields_conformance.json 4/4 checks true (chat seed=8601, manifest slot 482468394, trace root recomputed; embeddings default seed matches input_sha derivation).
Honest limit: trace_root commits adapter/upstream receipt fields and slot; a staked multi-hop 2.9 router trace remains pending R26.
