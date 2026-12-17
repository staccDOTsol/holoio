# RESULT — R28

- **Item:** R28 (section 2.9) — Independent third-party replay/audit of live routing decisions and live trace root on canonical `/holoio/v1/run`
- **Proposed status:** **blocked** (honest; maximally advanced locally)
  - **Justification:** Live observation confirms canonical `/holoio/v1/run` still returns only the 8-field unrouted `hr1.holo-gw` receipt — **no `manifest_slot`, `f_version`, `seed`, `trace_root`** (3/3 tasks). Reference trace-root extension and an independent third-party replay/audit CLI now exist and pass local conformance, but (a) the extension is not deployed live, and (b) no outside human/third-party key has replayed and signed verify/retract cairns on live routing receipts. Local self-run (even with a distinct test key) is explicitly **not** outside verification; B07 remains blocked.
- **Live vs local/sim:**
  - **Live observed:** signature/key pin via two public Solana RPC witnesses, `/holoio/v1/pubkey`, live `/holoio/v1/run` receipts, live finalized-slot check, exact local HoloIO-1 replay against live outputs (3/3), and live cairn POST of a **self-run** verify cairn (HTTP 200, `task_state.status=self_verify_only`, `trust_moved=false`, `canonical=false`).
  - **Local/reference only:** `swarm/canonical_run_trace.py` extension + CBOR trace root/record (applied to the real live response body but signed with a throwaway local key; `live_deployed=false`), mocked-transport unit tests, reference `retract` behavior.
  - **No live server deployment was performed.**

## Files changed/added (by this worker)

- `swarm/canonical_run_trace.py` — reference canonical `/holoio/v1/run` receipt extension: D07-compatible `trace_root`, CBOR Merkle `run_trace_root` over route/execution decision leaves, trace record + leaf-0 proof, hr1 sign/verify, tamper/lookup verification.
- `swarm/r28_replay.py` — third-party replay/audit library: two-witness Solana pin-memo key/model read, hr1 verification, slot finality check, exact HoloIO-1 local replay, extension/trace verification, caller-key `holo/cairn/1` verify/retract signing and optional posting.
- `scripts/r28_independent_replay.py` — CLI entrypoint for the above (outside party runs with own `--key-file` and `--attestation independent_third_party`).
- `scripts/conformance_r28_canonical_run_live.py` — live canonical `/run` observation probe (signature/body/slot/local replay + missing trace-field audit).
- `scripts/conformance_r28_canonical_run_extension.py` — local reference extension conformance on the real live `/run` response bytes (16/16 checks).
- `tests/test_r28_canonical_run_trace.py` — 7 offline tests.
- `tests/test_r28_independent_replay.py` — 5 offline tests with mocked live transport (including verify-on-honest, retract-on-tamper, partial scope, cairn size).
- `docs/R28_CANONICAL_RUN_TRACE.md` — live state, extension wire contract, gateway hook, third-party procedure, exact blockers.
- Evidence JSON: `results/r28_canonical_run_live_observation.json`, `results/r28_canonical_run_extension_conformance.json`, `results/r28_independent_replay_selfrun.json`, `results/r28_independent_replay_selfrun_posted.json`.

Fetched from `https://raw.githubusercontent.com/staccDOTsol/holoio/main/...` for context (not modified by this worker): `swarm/{global_hop_trace,router_wan,bribe_v09,holo_cairn}.py`, `results/r26_route_trace_conformance.json`, `results/d07_receipt_fields_conformance.json`, `docs/{ROUTE_TRACE,RECEIPT_FIELDS,STRANGER_RECEIPTS,CA5_VERIFIER_FLOW}.md`, `inputs/wave2/w42/*`, `inputs/wave2/w43/*`, `inputs/wave2/w47/*`, `patches/holo-gw-receipt.*`, `tests/test_global_hop_trace.py`, and related scripts.

## Commands run

```bash
/root/holoio/.venv/bin/python -m unittest tests.test_r28_canonical_run_trace -v          # 7/7 OK
/root/holoio/.venv/bin/python -m unittest tests.test_r28_independent_replay -v         # 5/5 OK
/root/holoio/.venv/bin/python -m unittest tests.test_r28_canonical_run_trace tests.test_r28_independent_replay tests.test_global_hop_trace -v  # 31/31 OK
/root/holoio/.venv/bin/python scripts/conformance_r28_canonical_run_live.py           # exit 0, 3/3 exact replay; trace fields missing
/root/holoio/.venv/bin/python scripts/conformance_r28_canonical_run_extension.py      # exit 0, 16/16 local extension checks
/root/holoio/.venv/bin/python scripts/r28_independent_replay.py --task ack --src 010203040506 --key-file /tmp/r28_selfrun_key.json --out results/r28_independent_replay_selfrun.json
/root/holoio/.venv/bin/python scripts/r28_independent_replay.py --task ack --src 010203040506 --key-file /tmp/r28_selfrun_key.json --attestation self_run --post --out results/r28_independent_replay_selfrun_posted.json
```

## Test / evidence counts

- New unit tests: **12/12 passed** (7 canonical-run trace + 5 independent replay); with imported `test_global_hop_trace` regression: **31/31 passed**.
- Live observation (`results/r28_canonical_run_live_observation.json`): core exact receipt+replay checks **4/6 true**; 3/3 tasks (`ack`, `echo`, `frame`) exact live output replay from pinned checkpoint and valid Ed25519 receipt; **0/4** required trace fields present on all 3 tasks (`canonical_run_required_trace_fields_present_all_tasks=false`, `r28_closed=false`).
- Local reference extension conformance (`results/r28_canonical_run_extension_conformance.json`): **16/16 true** (`all_local_extension_checks_true=true`, `live_deployed=false`, `r28_closed=false`).
- Independent replay self-run (`results/r28_independent_replay_selfrun.json`): **13/15 true** with the 2 expected false checks being canonical trace extension fields/trace record (absent live); audit verdict `partial_exact_receipt_replay_only_canonical_trace_fields_missing`; signed valid verify cairn `scope=partial-exact-codec-receipt-replay-no-canonical-trace-root`; `self_run=true`, `outside_verifier=false`.
- Live cairn POST (`results/r28_independent_replay_selfrun_posted.json`): HTTP **200**, `ok=true`, `duplicate=false`, `pow_bits_required=0`, `task_state.status=self_verify_only`, `trust_moved=false`, `canonical=false` — confirms wire compatibility only, **not** outside verification.

## Exact evidence paths

- `results/r28_canonical_run_live_observation.json`
- `results/r28_canonical_run_extension_conformance.json`
- `results/r28_independent_replay_selfrun.json`
- `results/r28_independent_replay_selfrun_posted.json`
- `docs/R28_CANONICAL_RUN_TRACE.md`
- `swarm/canonical_run_trace.py`, `swarm/r28_replay.py`
- `scripts/r28_independent_replay.py`, `scripts/conformance_r28_canonical_run_live.py`, `scripts/conformance_r28_canonical_run_extension.py`
- `tests/test_r28_canonical_run_trace.py`, `tests/test_r28_independent_replay.py`

## Remaining gap / honest limitations

1. **Live exposure gap:** canonical `/holoio/v1/run` does not yet emit `manifest_slot`, `f_version`, `seed`, `trace_root` (or a recomputable run trace root/record). The reference gateway extension is local only (`live_deployed=false`); this worker did not deploy to holo-gw/chi-1/lt-1.
2. **Third-party replay (primary R28 blocker):** no outside human/third-party key has independently replayed and signed verify/retract cairns on live routing receipts. The posted verify cairn was signed by a locally generated key on this worker and is explicitly `self_run=true, outside_verifier=false`; it does not count as outside (B07 still blocked). Even an outside verify cairn would currently be ignored for trust by the live assigned-verifier pool.
3. **Observation notes:** live base header is 847 bytes; the reference extension makes a 1249-byte header (above w42's suggested 1024 cap, though SPEC sets no such cap). During probing, live receipt slots were ~586–612 slots behind the finalized head while still confirming as finalized; `slot_within_spec_verify_holoio1_300_slots` was false (recorded in the live JSON). `scripts/verify_holoio1.py` was not run directly because it requires a `HOLOSOL_API_KEY`/fleet token and `hf_upload/HoloIO-1/model.safetensors`; equivalent two-public-RPC pin/slot/checkpoint replay was performed by the new scripts using the in-repo pinned `model.safetensors` (sha256 `4cad7640…`).
