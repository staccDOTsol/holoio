<!-- holoio-bookend-top -->
> **HoloIO Lab — byte-native, verifiable I/O.** One live check: [`/holoio/v1/run?task=ack&src=000000070040`](https://rpc.holosol.xyz/holoio/v1/run?task=ack&src=000000070040) — Ed25519 receipt, key pinned in Solana memo `4PQxcE6w…`, verify with [`scripts/verify_holoio1.py`](scripts/verify_holoio1.py).
> **Models:** [HoloIO-1](https://huggingface.co/staccs/HoloIO-1) · [HoloIO-2](https://huggingface.co/staccs/HoloIO-2) · **Collection:** [HoloIO Lab](https://huggingface.co/collections/staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e) · **Gates:** 1–5 + 7 PASS (self-run), 6 measured/dropped · **No outside verifier yet · Coin not minted**
<!-- /holoio-bookend-top -->

# SPEC.md Review — HoloIO Swarm

**Reviewer:** w8_docs_evidence (parallel swarm worker)
**Evidence base:** `SPEC_PLAN.md` (which quotes the operative sections of SPEC.md), `REPORT.md`, `README.md`, and the machine-readable results in `results/` (`eval_final.json`, `unit_tests.json`, `xmemory_bench.json`, `results/e2e/*.json`).

> **Scope caveat (read first).** The full text of `SPEC.md` is **not present in this worker's directory**. This review covers the sections reconstructed in `SPEC_PLAN.md` (§0, §2, §3, §7, §10) and the cross-cutting requirements visible in this repository's evidence. Sections of SPEC.md that are not quoted in `SPEC_PLAN.md` (e.g. §1, §4–§6, §8–§9) are marked **UNREVIEWED** below and must be checked by the main agent against the authoritative `SPEC.md` before this document is treated as a complete review. No claim is made here about text that was not available.

---

## 0. One-paragraph verdict

The spec's core is **sound and unusually honest**: it separates paid demand from trust, gates before weighting, requires a same-base artifact-to-expert pipeline with hard rejections, and proposes a canonical-weight challenge based on slot-hash-derived prompts. The biggest blockers are **not conceptual but operational**: "verified" has no adversary model, trust/gating parameters are not frozen, the general adapter that GenKnowSub subtracts is unpinned, ingestion privacy lacks a deletion receipt, and anti-collapse has no numeric stop condition. All are fixable by turning them into schema fields + tests. Current evidence in this repo **proves** the runtime/organ/transport layer (see §Evidence crosswalk) but **does not yet prove** the swarm trust/gating/anti-collapse mechanics; the First Test in §10 should be the gate before any paid-lane claims.

---

## 1. Section-by-section critique

### §0 — Three-field receipt (`payment` / `verification` / `slot`)

**What's sound**
- The separation is the single most important design decision in the spec: `payment` is a demand signal only, `verification` is the sole training and trust input, `slot` is manifest/eligibility only. It structurally prevents "pay more → be trusted more".
- Fixed three-field receipt is cheap to canonicalize and sign; fits the byte-native framing already in `holoio/framing.py` (`HIOB` envelope + CRC-32) and the in-weight Ed25519 circuit.
- Slot eligibility frozen in the manifest gives in-flight request pinning, which is exactly what the §10 test needs.

**Underspecified / risky**
1. **Canonicalization for hashing/signing is undefined.** JSON key order, number encoding, unicode, timestamps, optional fields → two nodes can hash the "same" receipt differently. Without a canonical byte encoding, `verification` cannot be replayed deterministically.
2. **Do not put raw prompts/outputs in the receipt.** If `verification` carries example text, receipts become a privacy leak and an exfiltration channel.
3. **Verifier identity & adversary model absent.** Who is allowed to sign `verification`? What stops a paid client from also running a verifier key? What is the verification quota, retry policy, and time window?
4. **Replay/double-count.** Nothing says whether the same receipt can be submitted twice or across epochs; needs a nonce + epoch + dedupe key.
5. **Dispute path.** A wrong or malicious `verification` signature must be challengeable; no slashing/revocation field exists.

**Concrete acceptance criteria**
- [ ] Receipt schema `holoio.receipt.v1` with `network_id`, `epoch`, `nonce`, `payment{tx_ref,amount,unit,payer_commit}`, `verification{verifier_id,verifier_sig,result,examples_root,quota_used,window_start,window_end}`, `slot{manifest_hash,slot_index,commitment_level}`.
- [ ] Canonical serialization: deterministic key order, integer-only amounts, UTF-8 NFC strings, no floats; `receipt_hash = SHA-256(canonical_bytes)` must be byte-identical across Python/NumPy vs MLX (or any two independent implementations) — add a fixed test vector.
- [ ] Signature covers `receipt_hash` only, using Ed25519; unknown verifier keys rejected; revoked keys rejected by epoch.
- [ ] Dedupe: `(network_id, epoch, verifier_id, nonce)` unique; duplicate submission is a no-op and increments a `duplicate_receipts` counter.
- [ ] Receipt contains **hashes only** (no raw prompt/response bytes); a grep/AST test asserts no raw example text in serialized receipts.
- [ ] A receipt with valid `payment` but missing/invalid `verification` MUST NOT enter training data, trust ledger, or eligibility (unit + e2e assertion).

**Threats & mitigations**

| Threat | Mitigation |
|---|---|
| Paid-but-unverified volume buys trust | Admission path only reads `verification`; add test that bumps `payment.amount` and asserts trust unchanged |
| Receipt canonicalization collision | Fixed canonical encoding + cross-implementation test vector |
| Replay / double counting | Nonce + epoch dedupe key, single-use DB constraint |
| Privacy leak via receipts | Hashes only, no raw text; envelope size cap |
| Malicious verifier collusion | Verifier set sampled from independent nodes per epoch; challenge/slashing; minimum 2 independent verifiers for promotion-grade receipts |

**Evidence in this repo today:** Ed25519, SHA-256, canonical-ish blob framing (`HIOB` + CRC) and deterministic cross-backend parity exist and are tested (`results/unit_tests.json`: hash_circuits pass, 48 hash vectors; backend parity 8/8). Receipt schema itself is **not** in this worker's results → must come from `w1_receipt`/`w4_first_test`.

---

### §1 (not quoted in SPEC_PLAN.md) — **UNREVIEWED**

No text available in this workdir. Do not treat this section as reviewed. Main agent to check: role of base model/hash, lane definitions, and any parameter that §2/§3 depend on.

---

### §2 — Gating before trust weighting, Arrow + GenKnowSub, trust after gating

**What's sound**
- Gating unverified experts **before** trust weighting removes the "trusted but unverified" hole; benchmarking trust only after gating is the right ablation discipline.
- Arrow-style routing (per-layer `|x·v|` top-k then softmax) is concrete and cheap for a small expert pool.
- GenKnowSub (subtract a general adapter's update before computing prototypes) directly targets the known failure where routers match on generic style rather than expertise.

**Underspecified / risky**
1. **Trust math is not frozen.** No EMA window/half-life, no per-epoch decay, no bootstrap trust for a brand-new verified expert, no clamp, no cap on how fast one epoch can raise trust. Two implementations will diverge.
2. **GenKnowSub needs a pinned general adapter.** The spec says "subtract a trained general adapter" but not who trains it, its hash, its base hash, or when it is retrained. If it silently changes, prototypes drift and legacy experts mis-route.
3. **Arrow scaling.** Per-layer full softmax over `|x·v|` is O(N) per token per layer; fine for tens/hundreds, not for thousands. No fallback (hash partition / IVF / HNSW) or per-bucket cap.
4. **Batched/grouped apply correctness.** Grouped matmul must match sequential per-token apply; no tolerance or dtype contract.
5. **Trust after gating can still be gamed**: an expert can pass gating on a narrow, overfit challenge set; no held-out-by-slot eval in the spec.
6. **Threshold semantics missing**: gating confidence threshold, abstain/fallback-to-base behavior, and tie-breaking are unspecified.

**Concrete acceptance criteria**
- [ ] Frozen `trust.v1` constants in a schema file: `window_epochs`, `ema_alpha` (or half-life), `decay_per_epoch`, `bootstrap_trust`, `max_delta_per_epoch`, `min_verified_examples`, `gate_threshold`. Changing any requires a new schema version.
- [ ] Trust update is a pure function of (previous trust, verified result, epoch) with fixed test vectors; unverified/payment events cannot change trust (test).
- [ ] General adapter manifest: `artifact_hash`, `base_hash`, `training_corpus_hash`, `pinned_at_epoch`; router refuses to load if missing or base mismatch.
- [ ] Router has explicit capacity behavior: ≤ `N_max` (e.g. 256) experts exact; above that deterministic shard/bucket fallback with hard cap and a unit test proving the same top-k choice as brute force on a fixture.
- [ ] Batched grouped apply vs sequential per-token apply: max abs diff ≤ `1e-5` (float32) / `1e-12` (float64) or argmax-identical for logits; test on random + real hidden states.
- [ ] Metrics table produced by one command: base vs Arrow vs Arrow+GenKnowSub × (accuracy, avg context tokens, gate precision/recall, abstain rate), with gating ablation.
- [ ] Held-out later-slot eval: examples from slots newer than the training slice are *not* used for prototype fitting; reported separately.

**Threats & mitigations**

| Threat | Mitigation |
|---|---|
| Trust farming via Sybil verifiers | Independent verifier sampling, min verified examples, per-epoch trust delta cap, identity/epoch cost |
| Trust EMA param drift between nodes | Frozen constants + test vectors + schema version in manifest |
| Router matches style not expertise | GenKnowSub with pinned general adapter; held-out-by-slot eval; ablation without subtraction |
| Prototype poisoning | Gate before prototypes; reject unverified examples; outlier/duplicate prototype caps |
| Arrow O(N) collapse | Bucketed fallback + hard cap + brute-force equivalence test |
| Batch/sequential divergence | Numeric tolerance + argmax test in CI |
| Goodhart on gating set | Challenge quota split train/holdout; periodic fresh probe (`slot`-derived) |

**Evidence in this repo today:** base runtime/daemon/circuit behavior is proven on 3 nodes (13/13 each, 3/3 cross-node, 653 daemon requests 0 errors) and xMemory retrieval shows strong retrieval-efficiency headroom (`results/xmemory_bench.json`: 100% vs 63.9% best flat RAG at 35.8 vs 101.4 tokens). **Not proven here:** Arrow/GenKnowSub implementation, trust EMA, gating. Those are `w3_router`/`w1_receipt` outputs.

---

### §3 — "One artifact in → one gated expert out"

**What's sound**
- Hard rejections (quants, `base_hash` mismatch, unverified examples) are the right fail-closed defaults and match the byte-native artifact model.
- Pipeline validation → verify → train → eval → fingerprint → manifest → serve is a clean, testable state machine.
- Fingerprinting an artifact before serving gives deterministic identity for manifests and in-flight pinning.

**Underspecified / risky**
1. **`base_hash` definition** (weights-only? config too? tokenizer?) and **quant detection** method are unspecified — a malicious actor can ship a quantized/re-packed base with a matching claimed hash if only metadata is checked.
2. **Safe deserialization**: repo uses `safetensors` (safe) but pipeline must forbid pickle/torch `.bin`/`.pt` and any executable manifest.
3. **PII redaction** is listed as opt-in but has no deterministic redaction receipt, no retention period, no deletion path (including "delete from already-trained expert" impossibility statement).
4. **Rejection reasons** need stable machine codes so tests/E2E can assert them.
5. **Nothing states eval gates for promotion** (held-out exact/accuracy floor, max token cost, calibration), so "verified" is not falsifiable.
6. **Telemetry privacy**: logs must not contain raw prompts/manifests; current daemon logs are fine but pipeline logs need the same rule.

**Concrete acceptance criteria**
- [ ] `base_hash = SHA-256(canonical weights tensor list + config.json)`; compute over actual tensor bytes, not metadata; reject on any mismatch with explicit code `E_BASE_HASH`.
- [ ] Quant rejection: inspect tensor dtype + shapes + metadata format; allow only agreed float/int dtypes; reject `E_QUANT`.
- [ ] Reject unsafe formats (`E_FORMAT`) — no pickle/torch/zip; manifest schema is strict JSON with no code fields.
- [ ] Artifact fingerprint deterministic across two machines (test vector).
- [ ] Promotion gate: held-out exact/accuracy ≥ spec floor, context token cost ≤ cap, no regression on base tasks (`E_EVAL`).
- [ ] Redaction: deterministic regex/length rules, `redaction_receipt{counts, ruleset_version}`; raw prompt never logged (AST/grep test); `DELETE /examples` erases stored examples and marks derived expert provenance as tainted (honest note: gradient imprint in weights cannot be provably removed — state this in UI/docs).
- [ ] Rejection codes are stable enums and covered by unit + e2e tests.

**Threats & mitigations**

| Threat | Mitigation |
|---|---|
| Fake base via metadata | Hash over real tensor bytes + config; recompute on load |
| Quant/model substitution | dtype/shape whitelist + rejection code |
| Malicious artifact / code exec | safetensors-only, strict JSON manifest, no pickle, sandboxed load |
| PII in training or logs | Opt-in, redaction receipt, hash-only logs, deletion endpoint + taint flag |
| Unfalsifiable "verified" | Numeric promotion gates + held-out eval in pipeline output |
| Provenance forgery | Fingerprint computed from bytes; signed manifest |

---

### §7 — Canonical-weight proof (anti-imitation)

**What's sound**
- Slot-hash-derived challenge prompts + top-k logit hashes at fixed layers is the only credible cheap anti-imitation test short of weight disclosure.
- The relay caveat is stated honestly (a node that proxies to the original can always answer); the spec doesn't pretend to solve it.
- Deterministic challenges tie proof to manifest slot identity, so a copied artifact cannot replay another slot's transcript.

**Underspecified / risky**
1. **Layer selection** is unspecified; hashing one layer is gameable by fine-tuning that layer's head. Ties in top-k logits make hashes non-deterministic across backends.
2. **Quantization/jitter** across MLX vs NumPy vs Vulkan changes logits; need a dtype/quantization contract and tolerance/rank-based fingerprint (e.g. top-k *indices* + rounded logits, or rank correlation) rather than exact float hash.
3. **Challenge freshness / cache poisoning**: challenges must be drawn from slot hash + secret nonce not known in advance, and evaluator must not accept cached/stale responses.
4. **Relay** is unavoidable without heavy attestation; must be rate-limited and disclosed as residual risk.
5. **Distillation/theft** is not detected by logit hashes; only whole-artifact relay/copy is.

**Concrete acceptance criteria**
- [ ] Challenge set from `H(slot_hash || epoch || nonce)` with ≥ N prompts, including out-of-distribution slot-derived prompts not in any training set.
- [ ] Fingerprint over ≥ 3 fixed layers + final logits, top-k indices and rounded values; define tie-breaking (stable lexicographic by index) and float tolerance; test on MLX vs NumPy: identical indices and reported max delta.
- [ ] Pass criteria: ≥ 99% of challenges match fingerprint within contract; below → `E_CANON_FAIL`; repeated failure → quarantine.
- [ ] Freshness: nonce changes each epoch; stale/cached answer detection (challenge ids not replayable).
- [ ] Relay residual risk explicitly documented in manifest/card; per-verifier rate limits.

**Threats & mitigations**

| Threat | Mitigation |
|---|---|
| Copy/relay of weights | Slot+nonce-derived fresh challenges, multi-layer fingerprint, rate limits, residual-risk disclosure |
| Logit hash forged by head tweak | Multi-layer + final-logit fingerprint, held-out challenge set |
| Tie-induced nondeterminism | Stable index tie-break + index-based comparison + tolerance contract |
| Challenge leakage | Derive from secret nonce server-side; no pre-published prompts |
| Distilled clone | Not fully preventable; treat as residual risk; watermark/provenance tests best-effort |

---

### §10 — First Test

**What's sound**
- Scope is intentionally tight and falsifiable: one lane, exact schema checker, two same-base adapters, a paid-but-wrong injection, and manifest promotion + in-flight pinning. That is the minimal set that exercises receipt admission, gating, and manifest pinning together.
- "Read-only lane fixture" prevents the test from mutating shared state and makes it reproducible.
- Machine-readable JSON + logs makes the gate auditable.

**Underspecified / risky**
1. **Fixture determinism**: adapter training must be seeded/deterministic or the test cannot be re-run on another node (MLX vs NumPy).
2. **Paid-but-wrong definition**: wrong answer vs missing `verification` vs forged `verification` — all three should be tested; spec should name them.
3. **In-flight pinning assertion**: must assert the *old* manifest is used for a request started before promotion and the *new* manifest for requests after; needs explicit timing/hook to avoid flakiness.
4. **No explicit numeric pass thresholds** for adapter accuracy (except schema checks) and no runtime budget.
5. **Cleanup / isolation**: temp dirs, ports, checkpoint state must not leak between runs.

**Concrete acceptance criteria (Definition of Done — First Test)**
- [ ] Read-only lane fixture + strict schema checker (`json-schema`-equivalent + canonical hash) in `swarm/`; malformed receipt fails with stable error code.
- [ ] Two same-base adapters with signed (mock ed25519) manifests + deterministic fingerprints; reproducible on rerun.
- [ ] Slot-order replay of verified examples; held-out later-slot eval reported separately.
- [ ] Metrics table: base vs Arrow vs Arrow+GenKnowSub (accuracy, avg context tokens, gating precision/recall) + gating ablation.
- [ ] Paid-but-wrong receipt rejected from training set and trust ledger — asserted in unit *and* e2e (three variants: wrong answer, missing verification, bad signature).
- [ ] Mock finalized-slot manifest promotion; in-flight request pinned to old manifest (deterministic hook, not sleep race).
- [ ] One command runs everything and writes machine-readable JSON + logs; exit non-zero on any failed assertion.

**Threats & mitigations**

| Threat | Mitigation |
|---|---|
| Flaky concurrency test for in-flight pinning | Deterministic barrier/hook instead of sleep; assert both manifests observed |
| Non-reproducible adapters across backends | Fixed seeds + deterministic data + tolerance contract (or single-backend for First Test, explicitly noted) |
| Test mutates shared lane | Read-only fixture + temp workdir + cleanup in finally |
| False green from weak assertions | Each check emits a boolean + evidence artifact; harness exits non-zero on any false |

---

### §4–§6, §8–§9 — **UNREVIEWED** (not quoted in SPEC_PLAN.md)

Not available in this workdir. Main agent must review these against the full SPEC.md. Likely areas to check given repo context: payments/royalties (integer math, caps, dispute), personal lane bounds (8GB GPU/offload claims), compiled-skill certificates, slot semantics on Solana (commitment level, reorgs, activation delay). `SPEC_PLAN.md` already lists these as gaps 7–11; they remain open acceptance items, not verified by this review.

---

## 2. Cross-cutting threat model & required mitigations

### 2.1 Privacy / data minimization
- **Threats:** raw prompts in logs/manifests/receipts; PII in training examples; membership inference on experts; no deletion path; receipts replayable to reconstruct private data.
- **Mitigations (must be tested):** receipts and logs carry hashes/counts only; opt-in ingestion with deterministic redaction receipt; retention config + hard delete endpoint; derived-expert taint flag and documented "weights cannot be unlearned" limitation; size caps on metadata; no raw prompt in daemon logs (assert via grep in tests).

### 2.2 Anti-collapse
- **Threats:** router collapses to one/few experts; all experts converge to base style; adapter updates dominate base and lose general ability; GenKnowSub subtraction removes signal.
- **Metrics (require numeric thresholds):** entropy of routed-weight distribution over a fixed probe set; fraction of experts with ≥1% routed mass; n-gram/embedding novelty of each expert's outputs vs held-out external set; KL(expert||base) on base-task probes; base-task regression floor; duplicate-prototype rate.
- **Stop triggers:** route entropy < floor for K consecutive epochs → pause promotion; base regression > tolerance → reject artifact; one expert > max share → re-balance/flag. All triggers must emit JSON metrics.

### 2.3 Trust
- **Threats:** Sybil/paid trust farming; verifier collusion; trust EMA parameter drift; trust carried across manifest versions.
- **Mitigations:** trust only from `verification`; bootstrap trust fixed; per-epoch delta cap; independent verifier sampling; trust keyed to `(artifact_hash, manifest_hash)` so a new artifact starts clean; frozen EMA/decay constants with test vectors; audit log of trust deltas.

### 2.4 Gating & spot checks
- **Threats:** unverified expert bypassing gate; gating overfit to public challenge; spot checks predictable/ignored; gating done after trust weighting.
- **Mitigations:** gate before trust (code path assertion/test); random spot-check quota per epoch drawn after commitment (nonce); fail-closed on unverified; stable rejection codes; periodic fresh probes; report gate precision/recall and abstain rate.

### 2.5 Canonical weights
- **Threats:** copied/relayed weights; layer-specific head tweak; float drift between backends; tie nondeterminism; stale cached answers; distillation.
- **Mitigations:** multi-layer top-k index fingerprint with tolerance contract; slot+epoch-nonce fresh challenges; cross-backend test (MLX vs NumPy parity already 8/8 on runtime commands — extend to fingerprint); rate-limited relay disclosure; residual-risk note for distillation.

---

## 3. Definition of Done (First Test) and build order

**Definition of Done** — one command (`scripts/spec_first_test.py` or `swarm` CLI) returns exit 0 and a JSON artifact with every check `true`:
1. schema checker accepts valid receipt and rejects 3 malformed variants with stable codes;
2. two same-base adapters + signed manifests + deterministic fingerprints;
3. slot-order replay + held-out eval metrics table (base / Arrow / Arrow+GenKnowSub + gating ablation);
4. paid-but-wrong (wrong answer, missing verification, bad signature) rejected from training set and trust ledger;
5. mock finalized-slot manifest promotion + in-flight request pinned to old manifest (deterministic barrier);
6. clean temp/workdir, deterministic rerun, logs hash-only.

**Build order (each step has an exit gate before the next):**
1. **Canonical receipt + schema** (`w1_receipt`) — canonical bytes, hash, ed25519 sign/verify, test vectors. Gate: receipt unit tests + privacy grep test.
2. **Manifest + artifact pipeline** (`w2_ingest`) — `base_hash` over bytes, quant/format rejections, fingerprint, strict schema, hash-only logs. Gate: rejection-code tests.
3. **Router + gating + trust** (`w3_router`) — frozen trust constants, GenKnowSub with pinned general adapter, Arrow + bucket fallback, batch/sequential tolerance, trust-after-gating metrics. Gate: metrics table + equivalence tests.
4. **First Test harness** (`w4_first_test`) — wires 1–3 into §10; deterministic in-flight pinning; paid-but-wrong injections; JSON + non-zero exit. Gate: single-command green run + rerun determinism.
5. **Cross-cutting audits** — privacy grep/AST test, anti-collapse metrics emitted, canonical fingerprint MLX-vs-NumPy parity, spot-check quota test. Gate: all emitted in First Test JSON (or a companion audit JSON).
6. **Docs/evidence** (`w8_docs_evidence`) — README/REPORT/card update with only JSON-backed metrics; SPEC_REVIEW merged against authoritative SPEC.md. Gate: evidence lint passes.

---

## 4. Evidence crosswalk (what current results actually support)

| Claim | Evidence file | Status |
|---|---|---|
| Base model held-out 276/276 exact (100%), loss 0.00194, ppl 1.00194, token acc 99.98% | `results/eval_final.json` | Verified in JSON |
| Ablations (sha256 circuit, DeltaRAM zeroing, Tor circuit) change behavior and restore | `results/eval_final.json` | Verified in JSON |
| 8/8 unit/organ sections pass; backend parity 8/8; 48 hash vectors; 30 scapy packets | `results/unit_tests.json` | Verified in JSON (run recorded with tor 0.4.9.8) |
| 3-node cluster E2E 13/13 each, cross-node onion consistent, all_ok | `results/e2e/cluster_main.json` | Verified in JSON (step in metadata reads 19500; see cleanup note) |
| Live Tor v3 onion HTTP 200 in 4.169657 s via tor 0.4.9.8, live circuit | `results/e2e/tor_live_onion_http.json` | Verified in JSON |
| Live BitTorrent swarm: 3 handshakes (1 Ubuntu ISO peer + 2 Sintel peers) | `results/e2e/live_bittorrent_swarm.json` | Verified in JSON |
| AMD raw socket send success | `results/e2e/amd_raw_socket.json` | Verified in JSON |
| xMemory 100% vs 63.9% best flat RAG; 35.8 vs 101.4 tokens; 2.83–4.49× throughput; state queries 100% vs 27.8% | `results/xmemory_bench.json` | Verified in JSON (synthetic, 36 queries, deterministic extractive reader) |
| AMD Vulkan GGUF exact on all 6 tasks; 170–1074 tok/s; 26.5 req/s burst | `results/e2e/amd_vulkan_bench.json` | Verified in JSON |
| Clean checkpoint step 15500 | `results/e2e/tor_live_onion_http.json` (`node.step=15500`) and README | Verified for live onion node info; `cluster_main.json` and `eval_final.json` metadata still show `step=19500` from pre-correction logs |
| Swarm trust / gating / receipt / anti-collapse | — | **Not in this worker's results; must come from w1–w4** |

**Honest limitation:** this worker did not re-run the cluster, Tor, BitTorrent, GPU, or unit runs (they depend on the three-machine setup and would overwrite canonical evidence). All numbers above are read directly from the JSON artifacts; a local evidence-lint script (`scripts/verify_evidence.py`) checks that every metric asserted in the docs matches those JSON files.

<!-- holoio-bookend-bottom -->
---
### HoloIO Lab — verify everything, trust nothing you can't replay
- **Live call:** `curl -sD- "https://rpc.holosol.xyz/holoio/v1/run?task=ack&src=000000070040"` → hr1 Ed25519 receipt (`model_sha`, `input_sha`, `output_sha`, finalized `slot`, `f`, `body` hash)
- **Verify locally:** `python scripts/verify_holoio1.py --task ack --src 000000070040 --checkpoint model.safetensors` (checks pinned key from Solana memo via holosol + independent RPC, reruns HoloIO-1, compares output sha)
- **Models:** HoloIO-1 5.25M exact codec/byte model · HoloIO-2 14.37M fresh seed 7007 **394/436 = 90.37%** (not exact; original seed 3003 391/436 = 89.68%)
- **Truth:** Gates 1–5 + 7 PASS self-run, Gate 6 measured/dropped; `/v1/models` is slot-pinned `listed: true, canonical: false` signed hash list; no outside verifier yet; coin not minted.
- **Links:** [GitHub](https://github.com/staccDOTsol/holoio) · [Collection](https://huggingface.co/collections/staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e) · [HoloIO-1](https://huggingface.co/staccs/HoloIO-1) · [HoloIO-2](https://huggingface.co/staccs/HoloIO-2) · [endpoint brief](docs/HOLOIO1_ENDPOINT.md) · [marketing collateral](docs/MARKETING_COLLATERAL.md)
*MIT. Experimental research software — verify everything, trust nothing you can't replay.*
<!-- /holoio-bookend-bottom -->
