# RESULT — gap_l11 (SPEC item L11)

- **Item id:** L11 (section 1)
- **Proposed status:** **partial** (advanced, not closed)
- **Priority:** high

## Justification

The live registry is now audited with cryptographic binding and honest
per-entry provenance, and local registry code can admit genuinely independent
receipt-verified serving nodes. The item stays **partial** because the actual
live gap remains: the live `/v1/models` response has **0** receipt-verified
independent serving nodes; all non-self entries are third-party
`hfindex`/Hugging Face router listings; `canonical=false` everywhere; no
k-independent-verifier set exists (D06).

Live probe at 2026-12-17 (generated_unix 1797546510) observed:
- `GET https://rpc.holosol.xyz/v1/models` HTTP 200
- total **158** entries: **62** `self_run=true`, **96** `self_run=false`,
  `canonical_true=0`
- the 96 non-self entries are 5 NVIDIA/Nemotron HF-router models expanded to 96
  hfindex prompt-routed lanes (`providers` included nebius/deepinfra/baseten/
  coreweave/crusoe/fireworks-ai/modelrun/primalabs/river)
- registry response `x-holo-receipt` (`hr1.holo-gw...`): Ed25519 signature,
  canonical payload, body SHA-256, kind=`registry`, and finalized slot
  proximity all verified; signer key matches live `/holoio/v1/pubkey` and the
  Solana pin memo `4PQxcE...` confirmed by two public RPC witnesses
- fail-closed provenance counts: `operator_self_run_entries=62`,
  `listed_not_receipt_verified=96`,
  `receipt_verified_independent_serving_nodes=0`
- live operator self-run `GET /holoio/v1/run?task=ack&src=000000070040` returns
  a valid `hr1` inference receipt whose `model_sha` matches the registry
  `holoio-1` entry (operator self-run, **not** independent)
- one representative non-self lane call without a prepaid key returned HTTP 401
  with no `x-holo-receipt` (spot check only, not a claim about all 96)
- `/holoio/v1/cairns/verifiers`: 2 configured staked keys, `canonical=false`

Note: AGENT_CONTEXT recorded 159/63/96. The live count is dynamic; at this
probe one ephemeral self-run entry was absent, yielding 158/62/96. Both are
consistent with the same registry behavior (62/63 self-run operator entries,
96 non-self listings).

## Files changed / added

Added:
- `holoio/registry_provenance.py` — fail-closed provenance classification,
  `hr1` Ed25519 verification (signature/canonical/body/kind/slot), independent
  attestation check (non-operator key + `model_sha` binding), entry/payload
  enrichment/audit, configured independent-node probe.
- `scripts/l11_registry_discovery_audit.py` — live evidence generator; verifies
  registry receipt, Solana key pin via two RPCs, slot finality, counts,
  self-run receipt probe, representative non-self probe, verifier pool context.
- `tests/test_l11_registry_discovery.py` — 13 unit/integration tests (all local;
  test keys and local HTTP server clearly not independent parties).
- `docs/L11_REGISTRY_DISCOVERY.md` — details, live evidence, exact remaining gap.
- `results/l11_registry_discovery_audit.json` — live audit evidence.

Changed:
- `scripts/holowire_registry.py` — local-only update: emits per-entry
  `provenance`, `serving_verification`, `serving_verification_reason`,
  `receipt_verified_independent`, `independent_serving_node`,
  `canonical_status`, optional `serving_attestation`; manifest
  `provenance_policy`, `provenance`, and provenance counts; supports optional
  configured `independent_nodes` / `operator_keys` from
  `/etc/holowire/sources.json` or env. Not deployed to chi-1/lt-1 by this
  worker.
- `docs/LIVE_GRAPH.md` — availability registry provenance/L11 note.

## Commands run

```bash
/root/holoio/.venv/bin/python -m py_compile \
  holoio/registry_provenance.py scripts/holowire_registry.py \
  scripts/l11_registry_discovery_audit.py tests/test_l11_registry_discovery.py
/root/holoio/.venv/bin/python scripts/l11_registry_discovery_audit.py \
  --out results/l11_registry_discovery_audit.json
/root/holoio/.venv/bin/python -m unittest tests.test_l11_registry_discovery -v
```

Also probed live endpoints:
- `https://rpc.holosol.xyz/v1/models`
- `https://rpc.holosol.xyz/holoio/v1/pubkey`
- `https://rpc.holosol.xyz/holoio/v1/run?task=ack&src=000000070040`
- `https://rpc.holosol.xyz/holoio/v1/cairns/verifiers`
- `https://rpc.holosol.xyz/v1/chat/completions` (representative unauth probe)
- Solana public RPCs: `solana-rpc.publicnode.com`, `api.mainnet-beta.solana.com`
  (pin memo `4PQxcE...` and slot finality)

## Test counts

- `tests.test_l11_registry_discovery`: **13 passed / 13 run** (0 failures, 0
  skips, ~2.0 s). Covers fail-closed listing classification, self-asserted
  flag rejection, operator-key rejection, independent Ed25519 receipt
  promotion, tampered body/signature/model_sha/kind/slot rejection,
  noncanonical payload rejection, local mock independent-node HTTP probing,
  registry builder provenance emission with and without valid attestation, and
  offline audit behavior.
- No existing repo-wide suite was run because this worker copy lacks the
  `swarm/` package (many existing tests import `swarm`); only the new
  self-contained L11 suite and compile checks were run. Not claiming broader
  suite status.

## Evidence paths

- `results/l11_registry_discovery_audit.json` — live probe evidence:
  - `counts`: total=158, self_run_true=62, self_run_false=96,
    canonical_true_claimed=0, canonical_true_verified=0,
    receipt_verified_independent_serving_nodes=0,
    listed_not_receipt_verified=96
  - `registry_receipt`: ok=true, signature_ok=true, canonical_ok=true,
    body_ok=true, kind=registry, slot finality verified by two RPCs
  - `key_pin`: ok=true, memo matches expected holo-gw key on both RPCs
  - `self_run_receipt_probe`: ok=true, independent=false
  - `non_self_listing_probe`: HTTP 401, no receipt header
  - `verifier_pool`: 2 staked keys, canonical=false
  - `gap_closed`: false
- `docs/L11_REGISTRY_DISCOVERY.md`
- `tests/test_l11_registry_discovery.py`

## Remaining gap (exact blocker)

1. Zero independent non-operator serving nodes: no third-party key signs
   serving/registry responses for any listed model, so all 96 non-self entries
   remain listings, not receipt-verified serving nodes.
2. `canonical=false` everywhere; only 2 configured staked verifier keys appear
   live, not k independent outside verifiers (also D06/B07 gap).
3. Closing L11 requires an outside operator to run a serving node with its own
   Ed25519 key signing `hr1` model_sha-bound receipts and have that key admitted
   as non-operator in registry config. That cannot be fabricated locally.

## Live vs local/sim distinction

- **Live:** `results/l11_registry_discovery_audit.json` is a real probe of the
  live public endpoint, with live Ed25519 receipt verification, live Solana
  memo pin check via two public RPCs, live finalized-slot check, live
  `/holoio/v1/run` receipt binding, live unauth listing probe, and live
  verifier-pool read.
- **Local/not live-deployed:** `holoio/registry_provenance.py`, the
  `scripts/holowire_registry.py` provenance/independent-node changes,
  `scripts/l11_registry_discovery_audit.py`, docs, and all test keys/local HTTP
  server tests. The registry code changes were **not** deployed to chi-1/lt-1;
  live registry responses do not yet contain the new provenance fields (the
  audit computes classification externally from the live payload).
- No fake tests, no paid external calls, no live deployment claimed.
