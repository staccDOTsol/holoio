# RESULT.md — gap_l11 (SPEC L11)

## Item
- **ID**: L11 (section 1)
- **Title**: Registry discovery: `/v1/models` live 159 models, 63 self_run=true, 96 self_run=false NVIDIA/nebius, canonical=false; non-self are listings not receipt-verified independent serving nodes
- **Proposed status**: **partial** (maximally advanced locally; exact external blocker remains)

### Justification for `partial`
- Re-verified live: `/v1/models` = 159 models (63 `self_run=true`, 96 `self_run=false`, 0 canonical), with a valid pinned-key `hr1` registry receipt and a manifest `sha256` that recomputes from the live `experts` list.
- Proved the 96 non-self entries are exactly a live Hugging Face router catalogue snapshot: 5 `nvidia/Nemotron-*` base models (third-party providers nebius/deepinfra/baseten/coreweave/crusoe/river/primalabs/fireworks-ai/modelrun) + 91 prompt-routed capability lanes mapping 1:1 to those models; the 5 base ids and provider lists exactly match a fresh live HF router discovery, and one real HF-router completion returned 200 via Nebius/OpenRouter with **no** `X-Holo-Receipt`.
- Implemented the missing software capability (`serving_evidence` tiers + non-operator `holoio/serving-attestation/1` + `hr1` verification in `scripts/registry_evidence.py`, wired into `scripts/holowire_registry.py`), validated by 15 unit tests and a local end-to-end synthetic attestation simulation.
- It is **not pass** because no real outside/non-operator serving node with a pinned key exists, the live registry process (`/opt/holoio-bench/holowire_registry.py`) was not modified/deployed (cwd-only worker), live `/v1/models` still lacks the new evidence fields, and `canonical=false` everywhere (verifier pool remains 2 configured first-party keys).

## Files changed / added (all under worker cwd)
- `scripts/registry_evidence.py` — **new**. Pure evidence-tier module: `classify_entry`, `verify_serving_attestation` (Ed25519 attestation + embedded hr1 receipt over response bytes, freshness, model binding, operator-key independence), `annotate_entry`, `summarize_counts`, loaders. Defines tiers `receipt_verified_independent`, `receipt_verified_operator`, `node_self_attested`, `operator_live_probe`, `hfindex_listing`, `third_party_listing`.
- `scripts/holowire_registry.py` — **modified** (additive): annotates every entry with `serving_evidence`, `receipt_verified`, `independent_serving_node`, `evidence_note`; manifest gains `evidence_policy`, `evidence_counts`, `canonical_reason`, `counts.by_serving_evidence`; reads optional `/etc/holowire/independent_nodes.json` + `/etc/holowire/operator_keys.json` (or env). Manifest canonical rule string unchanged.
- `scripts/registry_discovery_audit.py` — **new**. Read-only live audit producing `results/registry_discovery_audit.json`.
- `scripts/registry_attestation_sim.py` — **new local-only**. Synthetic ephemeral-key attestation simulation through full `holowire_registry.build()`.
- `tests/test_registry_discovery.py` — **new**. 15 offline unit tests (no network).
- `docs/REGISTRY_DISCOVERY_EVIDENCE.md` — **new**. Live snapshot, tiers, attestation schema, remaining gap.
- `docs/LIVE_GRAPH.md` — **edited** availability-registry section with L11 evidence summary.
- `results/registry_discovery_audit.json` — **new live evidence** (19/19 checks true).
- `results/local_registry_build_probe.json` — **new local build probe** (159 entries; tiers 63 operator_live_probe / 96 hfindex_listing; manifest sha recomputes; `live_deployed=false`).
- `results/local_registry_attestation_simulation.json` — **new local-only sim** (8/8 checks true; `local_only=true`, `live_deployed=false`).
- `RESULT.md` — this file.

## Commands run and outcomes
1. Live probe/audit:
   - `/root/holoio/.venv/bin/python scripts/registry_discovery_audit.py`
   - exit 0; `checks_all_true=true`; 19 checks; timestamp `generated_unix=1797541446`.
   - Observed: total=159, self_run_true=63, self_run_false=96, canonical_true=0, receipt_verified_true=0, independent_serving_node_true=0; tiers `{operator_live_probe: 63, hfindex_listing: 96}`; owned_by `{holoio:53, local:2, nvidia:104}`.
   - Registry receipt: `x-holo-receipt` signature valid under pinned `/etc/holoio/keys/holoio1_ed25519.json`, canonical true, body sha matches.
   - Manifest sha256 recomputed from live experts == live manifest sha (`2fb40b7b...` at run; dynamic).
   - HF provenance: 5 base ids exact match + provider sets exact match + 91/91 lanes map; live chat probe model `nvidia/NVIDIA-Nemotron-3-Nano-30B-A3B-BF16` status 200 via Nebius/OpenRouter (`x-inference-provider: openrouter`), `has_x_holo_receipt=false`.
   - Gateway lane `nemotron-3-nano-30b-a3b/coding` without key: HTTP 401 `missing_api_key`, no receipt.
   - Cairns: verifier_pool 2 (= staked keys 2, no outside keys), state canonical=false, post_count=494, returned 200 posts with 39 distinct authors (only the 2 configured verifier keys present from pool).
2. Unit tests:
   - `/root/holoio/.venv/bin/python -m unittest tests.test_registry_discovery -v`
   - **15 tests, 15 passed, 0 failed** (0.068s).
3. Local registry build probe:
   - inline import `holowire_registry.build()` -> 159 entries, tiers `{hfindex_listing:96, operator_live_probe:63}`, canonical_true=0, receipt_verified_true=0, independent=0, manifest sha recompute true; saved to `results/local_registry_build_probe.json`.
4. Local synthetic attestation simulation:
   - `/root/holoio/.venv/bin/python scripts/registry_attestation_sim.py`
   - exit 0; **8/8 checks true**: target `holoio-2` upgraded to `receipt_verified_independent` with `receipt_verified=true`, `independent_serving_node=true`, `canonical=false`; manifest counts 1 receipt_verified; other 158 entries unchanged.
5. Compile:
   - `/root/holoio/.venv/bin/python -m py_compile scripts/registry_evidence.py scripts/holowire_registry.py scripts/registry_discovery_audit.py scripts/registry_attestation_sim.py tests/test_registry_discovery.py` -> `COMPILE_OK`.

## Exact evidence paths
- `results/registry_discovery_audit.json` (live, 19/19 checks: `checks_all_true=true`)
- `results/local_registry_build_probe.json` (local build, `live_deployed=false`)
- `results/local_registry_attestation_simulation.json` (local-only synthetic, `local_only=true`, `live_deployed=false`)
- `docs/REGISTRY_DISCOVERY_EVIDENCE.md`
- `docs/LIVE_GRAPH.md`
- `scripts/registry_evidence.py`, `scripts/holowire_registry.py`, `scripts/registry_discovery_audit.py`, `scripts/registry_attestation_sim.py`, `tests/test_registry_discovery.py`

## Remaining gap
- **External blocker**: no outside/non-operator serving node has a pinned non-operator key or publishes a valid `holoio/serving-attestation/1` + `hr1` receipt for any listed model. All 96 `self_run=false` entries are HF router / hfindex listings served by third-party providers with no HoloIO receipt; all 63 `self_run=true` entries are operator-probed first-party lanes.
- **Deployment blocker**: the patched registry is local to this worker cwd; the live registry (`/opt/holoio-bench/holowire_registry.py`, process 898340) was not touched, so live `rpc.holosol.xyz/v1/models` still returns the pre-change schema without `serving_evidence` fields (audit records `live_deployed=false`, `nonself_missing_evidence_fields=96`).
- **Canonical blocker (D06)**: `canonical=false` on every entry/manifest and cairn state; verifier pool is still 2 configured first-party keys and 0 outside keys. Closing requires k distinct staked outside verifiers and a real non-operator node attestation.

## Live vs local/sim distinction
- **Live (read-only probes only, no deployment)**: `https://rpc.holosol.xyz/v1/models` (HTTP 200, valid pinned-key registry receipt), `https://router.huggingface.co/v1/models` (5 Nemotron models), one real HF-router completion (HTTP 200, provider Nebius/OpenRouter, no `X-Holo-Receipt`), `https://rpc.holosol.xyz/v1/chat/completions` unauthenticated 401, `https://rpc.holosol.xyz/holoio/v1/cairns{,/verifiers,/state}`. No live deployment claimed (`live_deployed=false`).
- **Local**: `scripts/registry_evidence.py` implementation, patched `scripts/holowire_registry.py` build(), 15 unit tests, local build probe.
- **Simulation (local only)**: `scripts/registry_attestation_sim.py` uses an ephemeral synthetic Ed25519 node key and synthetic response bytes to prove the attestation upgrade path; it is explicitly not a real independent serving node.
