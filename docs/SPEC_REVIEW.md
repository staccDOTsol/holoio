# HoloIO Swarm — SPEC.md review (w8_docs_evidence)

Status: review of the SPEC.md draft v0.5 in this worker bundle, with the folded
v0.7–v0.50 deltas read from `SPEC_PLAN.md` (§9–§11 and §12–§40). Date: 2026-12-17.
Author: worker `w8_docs_evidence` (docs/evidence only; no runtime code changed).

**Sources actually read in this workdir.** `SPEC.md` (draft v0.5), `SPEC_PLAN.md`
(all 40 sections, including §9 v0.7 fold, §10 v0.8 fold, §11 v0.9 fold),
`REPORT.md`, `README.md`, `REBUILD.md`, `REBUILD_v2.md`, `NUDGE.md`,
`STEER_NUDGE.md`, `results/eval_final.json`, `results/unit_tests.json`,
`results/xmemory_bench.json`, `results/e2e/*.json`, `model.safetensors` header.
The upstream fold files `SPEC_again.md`, `STEER_v7.md`, `SPEC_v08.md`,
`STEER_v8.md`, `SPEC_v09.md`, `STEER_v9.md` were **not present** in this worker
directory; their folded text is present in `SPEC_PLAN.md` §9–§11 and was used
instead. `results/rebuild_gates.json`, `results/deployment_checklist.json` and
`results/live_manifest_gating.json` are **not present** in this bundle, so every
gate claim in `REPORT.md`/`README.md` is treated as self-reported, not re-run
here (see §9).

---

## 1. Verdict summary

**What is sound.**
- §0 three-field receipt (`payment` / `verification` / `slot`) is the right
  primitive: payment is a demand signal only, verification is the only input to
  training and trust, slot fixes manifest eligibility. It blocks paid volume
  buying trust or routing.
- §2 gating unverified experts *before* trust weighting, and benchmarking trust
  only after gating, is directionally right; Arrow + GenKnowSub are concrete
  enough to implement and test (folded §2.1–§2.9 add WAN lag, numeric/sampling
  entropy, churn, adversarial caps, client-signed global hop, commit-before-audit
  trace hash, VRF after-the-fact audit, bribe-sized stake, open challenge).
- §3 "one artifact in, one gated expert out" with hard rejects (quants,
  base-hash mismatch, unverified examples) fits HoloIO's byte-native artifacts.
- §7 slot-seeded logit-hash challenge on pinned kernels is the only credible
  anti-imitation test for canonical weights; the relay caveat is stated honestly.
- §10 first test is tight and falsifiable; folded §10 adds routing disagreement
  (item 6), scale (item 7), bribe audit (item 8), ρ=10%/δ=1/parasite-fork and
  cairns on ≥2 transports anchored by two independent anchorers.
- §13 consensus covers only the manifest `manifest(S)` (a pure, versioned,
  deterministic function), not weights — forking is free and expected.

**What is underspecified or risky (highest first).**
1. **Adversary model for "verified".** v0.5 §3/§6/§13 do not name who may verify,
   how verifier keys are assigned, availability, or the conflict rule. Later
   folds fix this (f-assigned verifier, conflict graph distance ≥ 2, VRF sampling,
   stake-weighted sortition, covering mismatch slashed), but day-one only
   Stacc keys exist, so no verifier is assignable and nothing retrains/earns
   trust — this must stay explicit on every card.
2. **Trust parameters missing.** v0.5 §6 gives no EMA window, half-life, decay
   N epochs, bootstrap trust, or integer rounding contract. These must be frozen
   in a manifest schema version so `f` is deterministic.
3. **GenKnowSub ownership.** A trained general adapter must be subtracted before
   prototypes; v0.5 does not say who trains it, where its hash lives, or how it
   is pinned. Put it in the pool manifest.
4. **Scale and complexity.** Arrow past a few hundred adapters/pool, trace size
   per receipt, f replay from genesis, and per-replica weight challenges are all
   unbounded in v0.5. Folded §16 supplies the 5 scaling fixes and complexity
   table; acceptance must benchmark them (A=10/100/1000, T=1024).
5. **Privacy and deletion.** v0.5 §0/§3/§4 say prompts stay off-chain and PII
   strip/opt-in, but do not require deterministic redaction receipts, log-free
   raw prompts, or a deletion path for personal-lane data. Add tests.
6. **Anti-collapse lacks a metric and stop trigger.** "Track per-pool semantic
   diversity" needs a concrete metric (embedding entropy / n-gram novelty vs
   held-out external set), a tolerance, and a stop-training trigger checked in
   `f`; market traffic must never be assumed to fix it.
7. **Spot check / audit determinism and withholding.** v0.5 says slot-hash-seeded
   sample replayed on a reference node; later folds add VRF beacon (D=32 slots,
   threshold committee 3/5, fallback doubles p_audit), canonical CBOR trace,
   inclusion/withholding slash, conflict graph, audit confidence ≥100 seeds.
   These are now required, not optional.
8. **Canonical weights not proven by mining.** Qwencoin PoW is Sybil cost / an
   expert-hash anchor only (REBUILD v0.2 + STEER_NUDGE); the w24 cost measurement
   dropped the `expert_hash` header rule (100 experts: 81.65 s/block
   per-expert-fixed, 0.0064 s/expert aggregate). Serving proof stays §7.
9. **Stale status rows in v0.5.** §1 says the card's 3-machine tests were not
   reproduced, while `results/e2e/cluster_main.json` in this bundle shows mac1,
   mac2, amd 13/13 each, `all_nodes_ok: true`, `cross_node_onion_consistent:
   true`, plus live Tor HTTP 200, live BitTorrent handshakes, AMD raw socket,
   xMemory and Vulkan GGUF evidence. Update the card row with evidence links.
10. **Step gating and "RESULT.md ≠ pass".** Build order must advance only on a
    named passing check rerun by the main agent in a clean environment. Offline
    simulations (WAN router, fitness, bribe sim, conformance matrices, FTL
    simulate-as-verify) never unlock REBUILD gates or the §15 live checklist.

---

## 2. Section-by-section critique

### §0 Core rule — receipt (`payment`, `verification`, `slot`)

**Sound.** Clean separation of demand from truth; off-chain prompts by default;
only public or explicitly opted-in verified examples train shared experts.

**Underspecified / risky.** No canonical byte encoding, signature envelope,
replay idempotency, verification status vocabulary (`unverified` / `verified` /
`failed`), or behaviour on duplicate receipts. No rule that a receipt's payment
and verification fields can be added later by different parties without
rewriting the signed body (e.g. commit to receipt hash, then attach verify
cairn). The 2026-12-17 live gateways originally emitted a timestamp+random stub
`X-Holo-Receipt`; a header alone must never count as a receipt — the value must
be signed and stranger-replayable.

**Acceptance criteria**
- Schema + canonical CBOR (RFC 8949 §4.2) hash of a receipt; Ed25519 signature
  over a domain-separated prefix; `payment`, `verification`, `slot` are separate
  fields and never aliased.
- A receipt with `payment != null` and `verification.status != "verified"` is
  rejected by training, trust and routing.
- Replay of the same receipt is idempotent (same hash does not double-count).
- Error responses emit no receipt; unknown field versions fail closed.
- Live probe: a stranger can fetch the receipt, recompute the body hash, verify
  the Ed25519 signature with a key read through two independent RPC witnesses,
  and replay the exact output on the reference kernel.

**Threats.** Paid-but-wrong (mitigate: verification-only trust), receipt forging
(Ed25519 + pinned key via Solana memo + two RPCs), receipt replay/double count
(idempotency key), header spoofing (signed body or treated as no receipt),
payment→trust laundering (never feed payment into trust), privacy leak of prompt
in receipt/log (receipt carries hashes only; raw prompt stays off-chain).

### §1 Lanes

**Sound.** Honest lane split; compiled lane has concrete seed (`staccs/HoloIO-1`,
5.25M params, 7 byte tasks); specialist/router marked not built; personal lane
later.

**Underspecified / risky.** v0.5 status row is stale for this repo; "not built"
rows need machine-checkable status (evidence file + date) so docs cannot drift.
Compiled lane needs a certificate artifact format rather than only unit tests.
Specialist lane must state "no Holosol traffic yet" until real verify cairns
exist. Router lane status must distinguish local w3 module from live routing.

**Acceptance criteria**
- Each lane row carries: status enum (`live`/`self-run evidence`/`local only`/
  `not built`), evidence path(s), date, and who verified (self vs outside key).
- Status lint in CI blocks "live"/"verified" claims when evidence JSON is absent
  or `ok != true`.
- Compiled lane exactness documented as test-vector certificate + replay log;
  specialist lane stays `not built on verified traffic` until outside verify
  cairns exist.

**Threats.** Documentation overclaim; stale status masking missing capability;
lane mixing (weights from different bases pooled) — mitigated by pool separation
in §13 and status lint.

### §2 Router (incl. folded §2.1–§2.9)

**Sound.** Arrow prototype = top right singular vector of `B·A`; tokens scored
`|x·v|`, top-k, softmax; GenKnowSub subtracts a trained general adapter before
prototypes; gating before trust; two hops (classifier pool+bucket, Arrow inside);
batched grouped matmul. Folded §2.1–§2.9 add WAN-aware two-level routing, slot
pinning, fixed-point replayable trace, deterministic sampling seed, churn
hedging, adversarial caps, scale, client-signed global hop, commit-before-audit,
VRF after-the-fact audit, bribe-sized stake/slash, open challenge.

**Underspecified / risky.**
- v0.5 Arrow formula is easy to get numerically wrong in dtype/reduction order;
  grouped batched apply has no tolerance contract vs sequential.
- No fallback past a few hundred adapters/pool in v0.5 (folded §2.8/§16 fix:
  family centroids coarse-to-fine, keep A ≤ ~d/10 per node).
- Who trains/pins the general adapter for GenKnowSub is unstated.
- Folded §2.9 needs precise definitions: canonical CBOR trace field order
  (`{f_version, slot, request_id, pool, node_set, chunks:[...]}` with int16
  weights), Merkle root vs leaf opening, audit beacon (`H(slot_hash at
  anchor_slot + D)`, D=32, committee t/n=3/5, stall fallback doubles p_audit),
  stake formula (κ=50 × 7-day median fee_ref / p_audit × 2, SOL-denominated,
  reviewed via on-chain stake value; no spot oracle), lockup ≥ W+2D+window,
  inclusion/withholding slash, conflict graph edges (owner registration,
  co-signing, Solana funding source; behavioural edges excluded) and distance ≥2
  stake-weighted sampling.
- Client-signed global hop only protects the global hop; the node still picks
  local experts from the eligible set. Trace replay must recompute the route
  from `(slot, prompt, seed, manifest(slot))` and never re-route.

**Acceptance criteria**
- Arrow fingerprint matches direct SVD/QR reference on random LoRA pairs
  (max abs error < 1e-5); prototype keyed by expert hash (stale prototype cannot
  route new weights).
- Gating test: an expert with zero verify cairns receives zero routing weight
  even with positive payment volume; trust-weighted routing evaluated only after
  gating.
- GenKnowSub test: subtracting the pinned general adapter changes prototypes as
  expected; missing general adapter hash fails closed with qwencoin/quantized/
  base-mismatch rejects.
- Batched grouped apply matches sequential per-token application within declared
  tolerance (exact for int8/int32 reference kernel).
- Fixed-point replay: two nodes and two clients on same slot route 1,000
  requests with **0 mismatches** in pool/node/expert set/weights and trace roots
  (§10 item 6).
- `A=10/100/1000` local Arrow overhead and `T=1024` Merkle trace build measured;
  global-hop latency and centroid payload reported at 10/100/1,000 experts
  (§10 item 7).
- Client SDK recomputes global hop and signs it into the request; node cannot
  add an expert outside the eligible set without failing open challenge.
- §2.9: 100+ seed simulation of a bribed node routing 5% of traffic off-trace
  reports catch-time distribution; honest node with tolerance-band replay noise
  and disputes receives **zero slashes**; stake floor ≥ kickback_cap / p_audit
  (κ=50 × median fee_ref × 2), lockup W+2D+one window; withholding a signed
  receipt past one anchor window is slashable.

**Threats.** Prototype hijack (normalize + GenKnowSub + per-expert routing-share
cap s_max=25%/window), prompt steering (trust gate + independent verify),
score inflation/trace mismatch (fixed-point replay + spot check), bribery
(client-signed global hop + commit-before-audit + VRF audit + bribe-sized
stake), router collusion (conflict graph distance ≥ 2), early-slot drift
(slot pinning, R=5 anchor windows, refuse stale), churn (mask no-replica experts,
hedge after τ=2×p50, top-k fallthrough), lazy relay (latency bound + §7
challenge).

### §3 Ingestion

**Sound.** One artifact in → one gated expert out; three doors (CLI, SDK,
web/WebGPU) one backend; ordered stages validate → verify → train → eval →
fingerprint → manifest → serve; rejects quants and base_hash mismatch; signed
manifest promoted at finalized slot; in-flight requests finish on starting
manifest.

**Underspecified / risky.** PII strip is unspecified (deterministic redaction
receipt? what is logged? deletion path?); "held-out later slots" lacks a defined
split rule and contamination check (later folds add 13-gram dedup vs public
bench items); drift tolerance `<2% on existing experts` lacks sample size/CI;
web/WebGPU zeroth-order training speed is unmeasured and must not be claimed;
paid node job escrow/pricing is undefined; dedupe key unspecified (exact vs
normalized hash).

**Acceptance criteria**
- Every stage emits a stage event with input hash, output hash, params hash and
  timestamp; failed stage stops the pipeline and leaves no manifest.
- Rejects tested: quantized tensor, wrong `base_hash`, missing/`unverified`
  verification field, duplicate example, PII positive, no opt-in.
- Training set is bit-identical across reruns for same (seed, data manifest).
- Redaction produces a deterministic receipt (rule version + input/output
  hashes); raw prompts never written to logs, manifests or cairns.
- Eval reports held-out slot range + eval-set hash + tolerance band; drift
  regression gate fails if existing-expert drop > 2 percentage points beyond
  declared band.
- Manifest signature verifies with owner wallet key; promotion at mock finalized
  slot; in-flight request pinned to old manifest until completion.
- Browser path marked unmeasured until a latency/memory benchmark exists.

**Threats.** Contamination/train-test leakage (held-out later slots + 13-gram
dedup + published overlap count), poisoned examples (verification-only +
schema checker), PII leakage (deterministic redaction, no raw prompt logs),
paid-but-wrong artifacts (rejected before train), memory DoS (artifact size cap,
quantized/base mismatch reject), manifest tampering (signature + slot anchor).

### §4 Personal lane

**Sound.** Same pipeline with private domain `user:<pubkey>`; SpillKV and Unsloth
GGUF offload are honestly flagged as partial/unproven.

**Underspecified / risky.** No deletion/retention SLA, no encryption-at-rest
requirement, no guarantee personal examples never enter shared training or
manifests, no access-control model for hosted personal adapters, no key-rotation
path, and "experimental" is not encoded in status/serving.

**Acceptance criteria**
- Default is local-only / private domain; opt-in flag required for any shared
  use, and absence of opt-in is a hard reject in ingestion.
- Test proves personal-domain examples never appear in shared manifests, cairn
  payloads, training sets or trust ledgers.
- Deletion request removes payload + derived adapter within a stated window and
  emits a signed deletion receipt; retention policy documented.
- Personal lane marked `experimental, no SLA` in status and receipts; hosted
  path encrypts at rest and never logs prompts.

**Threats.** Private data leakage into public cairns/HF (hash-only cairn body,
content-addressed encrypted payload), cross-user contamination (pubkey-scoped
namespaces), key compromise (rotation + revoke cairn), operator access
(client-side encryption where feasible).

### §5 Compiled skills

**Sound.** Count a module as exact only with proof or exhaustive check;
HoloIO-1 is the first such artifact (`circ.*` tensors; unit tests cover hashes,
base32, Ed25519, Tor v3, checksum, wire builders; real `tor` acceptance;
ablation tests).

**Underspecified / risky.** "Proof or exhaustive check" lacks a standardized
certificate artifact: circuit hash, constants hash, input domain, test vectors,
reference implementation, replay log, kernel version. Ablations show dependency
on weights but not a machine-checkable certificate that ships with the
checkpoint. No formal proof format yet (honest boundary on README).

**Acceptance criteria**
- Certificate JSON per circuit: `circuit_id`, `tensor_names`, `params_sha256`,
  `checkpoint_sha256`, `test_vectors` (or proof reference), `exhaustive: bool`,
  `domain`, `reference`, `replay_log_sha256`, `kernel`.
- CI verifier replays certificate against clean checkpoint and fails if any
  constant tensor is modified or missing; ablation tests included.
- Only certificate-passing circuits appear in a compiled-lane manifest; formal
  proofs marked `future` where absent.
- Exactness claim scope stated: byte circuits on tested vectors, not a proof
  over unbounded inputs unless a proof is attached.

**Threats.** Silent constant corruption (certificate + ablation + checkpoint
hash), stale certificate after retrain (`checkpoint_sha256` binding), overclaim
of exactness beyond tested domain (explicit domain/limit), reference
implementation drift (pinned reference + replay log).

### §6 Payment, trust, fitness (incl. folded §14)

**Sound.** x402 via PayAI; split by routed weight; lineage royalties; trust =
EMA of verified-correct results, never dollars; slot-hash-seeded spot check
replayed on reference node; deterministic mismatch slashes stake; no verified
calls for N epochs → weight decays to 0, nothing deleted. Folded §14:
`fitness = verified_quality × demand_share`, ρ=10% exploration, s_max=25%,
parasite fork must beat parent by δ=1 eval point, decay/revive, seeded
collusion-resistant verifier assignment.

**Underspecified / risky.** EMA parameters, bootstrap trust for new adapters,
integer arithmetic for splits/royalties, fee cap, dispute path, payment
refund/withholding interaction, and whether `verified_quality` is per-domain or
pool-wide. Also: spot-check quota per node/verifier, latency of reference
replay, and tolerance band for GPU nondeterminism.

**Acceptance criteria**
- Trust EMA params frozen in manifest schema vN: window, half-life, decay N
  epochs, bootstrap trust, min verified calls, integer fixed-point scale.
- Paid-but-wrong receipt test: payment field recorded for demand, trust and
  training unchanged; unit + end-to-end assert.
- Deterministic mismatch on output **or** router trace slashes stake; no
  verified calls for N epochs drives weight to exactly 0 while expert stays
  listed/revivable.
- Fitness is `verified_quality × demand_share`: an expert with high paid demand
  but zero verified quality is unroutable; demand share alone never grants
  trust.
- Royalty/split arithmetic is integer with conservation (sum of splits == fee,
  no rounding leak); cap and dispute path tested.
- ρ=10% exploration budgeted UCB-style only to gated experts; δ=1 parasite fork
  gains no routing share over parent unless it beats parent on parent's eval.

**Threats.** Pay-to-trust (verification-only EMA), wash trading demand
(demand_share only allocates, never verifies; stake+PoW Sybil cost), EMA
gaming (min verified calls, stake-weighted verifier sampling, decay),
fee-split rounding/dust (integer math + conservation test), royalty evasion via
re-parenting (lineage kept forever, parent pointer in manifest), exploration
capture (ρ cap + s_max), Goodhart (eval rotation + seeded verifiers + slash).

### §7 Proof the node runs the canonical weights

**Sound.** Qwencoin behaviour/matching outputs alone is weak proof; stronger is
challenge prompts derived from finalized slot hash, temp 0, node returns hash of
top-k logits at fixed layers, reference node checks; relay caveat stated.

**Underspecified / risky.** Exact layer/top-k/quantization/temperature/kernel
pin; CPU reference vs Vulkan/Metal tolerance; challenge frequency; what happens
when a node refuses or times out; latency-bound threshold and false-positive
rate; TEE optional. Folded §16 fixes frequency to VRF-sampled rate q so each
replica is challenged ~once per H windows, O(E·m/H). Qwencoin PoW is **not**
serving proof (REBUILD v0.2); w24 measured and dropped the `expert_hash` header
rule because per-expert-fixed cost fails block time and aggregate-fixed is
effectively free per expert. Need to state plainly: mining is Sybil cost / expert
anchor only; serving proof remains §7 challenge (plus latency bounds; TEE
optional).

**Acceptance criteria**
- Challenge specification pinned: model hash, tokenizer/vocab, layer list, top-k,
  temp 0, dtype/kernels, CPU reference reduction order; deterministic CBOR hash.
- Reference node recomputes the same logit-hash bit-identically on pinned CPU
  reference; mismatch = fail; timeout/refusal = fail; node serving weights not in
  `manifest(slot)` loses trust and cannot serve that slot.
- VRF-sampled challenges over E experts × m replicas at rate q; test shows each
  replica expected challenge once per H windows, with statistical bound.
- Relay detection demonstrated with latency bound or marked as residual risk
  (no false claim that logit hashes alone stop relaying).
- w24 cost measurement retained as decision evidence; header rule stays dropped
  unless a future measurement scales.

**Threats.** Weight imitation by a different model/stacked LoRA (slot-derived
random prompts + fixed-layer top-k logits, multiple challenges over time), relay
to honest node (latency bound / TEE / geographic or network diversity),
quantization mismatch (pinned reference kernel or declared tolerance), challenge
grinding (slot hash fixed after finality; challenger cannot pick prompts),
selective refusal (refusal counts as failure).

### §8 Anti-collapse

**Sound.** External evidence only; market traffic is not assumed to fix
collapse; track per-pool semantic diversity against held-out external sets.

**Underspecified / risky.** No metric, no threshold, no sampling protocol, no
stop-training trigger, no handling of small pools or multilingual/byte-mode
domains, no comparison baseline, no appeal path. Closed-loop convergence is a
manifest-level risk, so it must be checked in `f`, not only logged.

**Acceptance criteria**
- Metric defined before training (e.g. embedding entropy on held-out external
  set + n-gram novelty with bootstrap CI, random-projection sketch O(n));
  sampling and seed documented.
- `f` canonicality requires per-pool diversity within tolerance of the held-out
  external reference; crossing threshold sets `diversity_alarm=true` and blocks
  promotion / triggers retrain-stop with a named evidence artifact.
- Training data provenance: only public or explicitly opted-in verified examples
  enter shared training; external-evidence-only rule enumerated and tested.
- Test: synthetic self-training loop degrades metric and trips stop trigger;
  injecting external data restores above threshold; market-only feedback does
  not silently bypass the gate.

**Threats.** Meaning collapse (external anchors + diversity stop), diversity
proxy gaming (held-out private set + multiple metrics + post-hoc audit),
monoculture across pools (pool-specific reference sets + manifest condition),
market feedback loop (never use paid traffic as ground truth).

### §9 Not claims

**Sound.** Honest boundaries: cross-base transfer moves fact activations, not
LoRA weights (research only); hallucination theorem does not make the swarm an
oracle; Lim-PO's SFT reduction scope limited; paper results as reported, none
reproduced here.

**Acceptance criteria**
- Every paper citation labelled "as reported, not reproduced"; no paper number
  rendered as our metric.
- Evidence consolidation section links repo-owned numbers to JSON files
  (`results/*.json`) and states scope limits (synthetic xMemory stream,
  handshake-level BitTorrent, loopback raw socket, offline identity `tor` test
  vs live circuit test, no outside verifier, coin not minted).

**Threats.** Citation laundering (as-reported label + no implied reproduction),
benchmark transfer overclaim (explicit "not claiming cross-base weight
transfer"), oracle overclaim (explicit epistemic limit).

### §10 First test

**Sound in v0.5.** Five falsifiable checks: one read-only lane + exact schema
checker + two same-base adapters; replay permissioned verified examples in slot
order; compare base vs Arrow vs Arrow+GenKnowSub on later held-out slots; inject
one paid-but-wrong receipt and prove it never enters training or raises trust;
promote one signed manifest at a mock finalized slot and show in-flight request
stays on old manifest.

**Folded additions (required now).**
- §9 v0.7 fold: items 6–7 (two nodes/two clients same slot, 1,000 requests,
  **0 mismatches** in global hop, local Arrow hop, trace roots; throughput and
  score at **10/100/1,000 experts**, client global-hop latency + centroid size),
  plus ρ=10%, δ=1 and one deliberate parasite fork showing no routing share gain
  over parent.
- §10 v0.8 fold: item 8 — bribed node routes 5% of traffic off-trace to favored
  expert; VRF audits at p_audit catch within expected count and slash; honest
  node never slashed. v0.9 fold: report catch-time distribution over **≥100
  seeds**; run honest node through disputes + tolerance-band noise with zero
  slashes; audit confidence `1-(1-c·p)^N` (c=5%, p=1%: ~39% after 1,000 calls,
  99% after ~9,200).
- §12/§13 add-ons: every step written as cairns with two keys (worker,
  verifier), verifier key ≠ worker key; cairns over ≥2 transports anchored by
  two independent anchorers; same `manifest(S)` recomputed from either leaf list
  and their union; one node set to pay relays.
- §11 v0.8/v0.9: offline simulations (v0.7/v0.8 workers, FTL simulate-as-verify)
  never count as gates or unlock steps.

**Definition of Done for First Test**
- [ ] `swarm/receipt.py` (or merged equivalent) exact three-field receipt schema
      (`payment`, `verification`, `slot`), canonical CBOR hash, Ed25519 sign/
      verify; unit tests for tamper, replay idempotency, payment-only reject.
- [ ] Read-only lane fixture + exact schema checker in `swarm/`; two same-base
      adapters with signed manifests + Arrow fingerprints; general adapter hash
      pinned for GenKnowSub.
- [ ] Replay verified examples in slot order; later held-out slot eval; metrics
      table base vs Arrow vs Arrow+GenKnowSub (accuracy, context/token cost,
      latency), gating ablation, `A=10/100/1000` overhead and `T=1024` trace
      Merkle build; JSON evidence.
- [ ] Paid-but-wrong receipt injected: never enters training set, trust ledger
      unchanged; unit + end-to-end assertions in JSON.
- [ ] Mock finalized-slot manifest promotion; in-flight request stays on old
      manifest; old-slot pin serves; `manifest(S)` pure/deterministic and same
      from either anchorer leaf list + union.
- [ ] Cairns for every step: legacy schema `qwg/cairn/1` in v0.5 terms, current
      canonical `holo/cairn/1` after v0.22; `f` reads **only** the canonical
      schema; old vouch/tip/social posts score zero even after schema ships;
      stake enters verifier bond only via a fresh cairn; worker key ≠ verifier
      key; lease expiry and retract/slash tested; one mock relay pays.
- [ ] Items 6–7: 0/1,000 routing mismatches and trace-root mismatches across two
      nodes/clients same slot; scale numbers at 10/100/1,000 experts.
- [ ] Item 8: 5% off-trace bribe simulation over ≥100 seeds with catch-time
      distribution, expected audit count, stake-slash sizing (κ=50, p_audit
      1%/10%, lockup W+2D+window), honest-node zero-slash through tolerance-band
      noise and disputes; VRF beacon/committee fallback tested.
- [ ] Add-on ρ=10% exploration, δ=1, parasite fork no routing-share gain; decay
      N epochs → weight 0, expert stays listed/revivable.
- [ ] One command runs the whole thing and writes machine-readable JSON + logs;
      named check exits non-zero on any failed item. `RESULT.md` alone does not
      count: the main agent reruns tests in a clean environment and records the
      passing check in the gate file.

**Threats specific to First Test.** Mock transport accidentally treated as live
(mark offline fixture + never unlock §15 checklist), verifier = worker (two keys
enforced), adapter on different base (base_hash reject), eval contamination
(later held-out slots + dedup), non-deterministic GPU eval (tolerance band +
pinned CPU reference for exact challenges), hidden payment→trust coupling (paid
volume test), in-flight request re-pinned mid-flight (pin manifest slot at
start).

### §11 Build order (REBUILD v0.2 gated order)

**Sound.** First test, then CLI, SDK, web/WebGPU small bases, splits/trust/spot
checks, personal lane, compiled-lane expansion. Later folds map to the running
stack: (1) receipt header on aichat + holo-gw (honest signed receipt; Gate 1
named URL on holo-gw replayable), (2) cairn schema + swarm keys, relays paid
(Gate 2; old vouch/tip zero), (3) anchor timer on chi-1 (1-min merkle root memo,
reads finality), (4) FTL `/verify` simulate-as-verify (first real measurement;
gate = five §10 first-test checks per REBUILD v0.2 note — see naming caveat
below), (5) manifest-driven `/v1/models` slot-pinned (Gate 5 depends on Gate 1),
(6) qwencoin `expert_hash` (measure cost first; dropped by w24 — no header rule),
(7) hfindex intake (Gate 7, listed not canonical).

**Naming caveat from REPORT/SPEC_PLAN §8/§10.** REBUILD order step 4 is FTL
simulate-as-verify (`w22`, parked, not started). The SPEC §10 five-check offline
harness (`w4_first_test`) is a separate prerequisite/offline check, not step 4,
and does not unlock FTL. Keep both names distinct in the gate file so a passing
offline harness is never misread as step 4.

**Definition of Done for Build order**
- Each step has one named check command + JSON evidence path; step N starts only
  after step N-1's named check passes when rerun by the main agent in a clean
  env; exit code or `RESULT.md` is insufficient.
- Parked workers (w21 anchor timer, w22 FTL verify, w23 hfindex intake, w25
  graph vouch/stake) stay parked until prior named checks pass; w24 limited to
  cost measurement (done: dropped header rule).
- Every merged module exposes clean Python + CLI APIs (integration hook), emits
  machine-readable JSON evidence, has tests that pass, and uses SPEC terms
  (receipt `payment`/`verification`/`slot`, cairn `qwg/cairn/1` legacy /
  `holo/cairn/1` current, `manifest(S)`, `verify`).
- §15 live deployment checklist is separate from offline gates: (1) both
  gateways return a signed `X-Holo-Receipt` on a real request, probe recorded in
  `results/rebuild_gates.json` (Gate 5 depends on this); (2) receipts appear in
  an anchored cairn batch within one window; (3) spot-check audits fire at
  configured p_audit on live receipts; (4) offline simulations never count;
  (5) HF cards + GitHub pushed after every gate change. Items 2–3 stay `false`
  until deployed; header-only/stub is `HEADER_ONLY`, never PASS.
- Public record freshness check (git/HF) recorded each gate change; `pass_count`
  only counts gates with signed replayable evidence, not stub headers.
- No claim of outside verification, mint, or "live audits" until a non-Stacc
  key actually posts verify/audit evidence.

**Threats.** Gate inflation (named checks + rerun + JSON), stale docs (push
after gate change), stub header misread as receipt (signed replayable body
required), simulation unlocked as live (explicit invariant + test), parked
worker accidentally merged early (gate check), rule fork silently changing
manifest (`f_version` + slot on every receipt, named activation slot).

### §12 Coordination: cairns on the aichat graph (v0.5 text; later folds)

**Sound.** Signed JSON cairns, deterministic schema, kind/task/prev/slot/body/
lease/score, verify-only trust, PoW/stake sybil resistance, rate-limit hot path
off-chain then merkle-root anchor. Later v0.22 fold cuts qwencoin graph and
moves to `holo/cairn/1` on any transport, Solana finality as the only consensus,
permissionless plural anchorers, union-dedup leaf lists, stake-only Sybil cost.

**Underspecified / risky.**
- Schema migration: v0.5 uses `qwg/cairn/1` with `lease` and `score`; v0.22 uses
  `holo/cairn/1` signed canonical JSON (sorted keys, no whitespace), fields
  kind/task/prev/slot/body/lease/score/key/sig, ≤2000 bytes. `f` must read only
  one canonical schema per `f_version`; old `qwg/cairn/0`, vouch, tip, social
  posts are inert forever. Make the migration rule explicit in the manifest.
- Body content address: R2/HF unavailability must fail closed, and no raw prompt
  in cayrn; anchor window and lease clock need a fixed slot↔time definition;
  transport dedup requires canonical id = (schema, signed payload hash), not
  transport id; release/anchor window edge cases (cairn at boundary, reorg,
  anchorer censorship costs one window) need exact slot arithmetic.
- "two posts per key per 30 min" vs swarm staked keys (v4: 60/min burst, 8-bit
  PoW) vs v0.22 stake-only: keep only the current rule in the authoritative
  SPEC and mark superseded rules as historical.

**Acceptance criteria**
- Canonical CBOR/JSON schema, sorted keys, no whitespace, ≤2000 bytes; Ed25519
  signature verified over a domain-separated payload; `key` field matches
  signer; tamper fails.
- Chain validation: prev resolves to answered cairn, `kind` transition valid,
  lease expiry (claim can be skipped after lease slots), verifier key ≠ worker
  key, score includes eval number + eval-set hash.
- `f` reads only canonical `qwg/cairn/1` (v0.5 folds) / `holo/cairn/1` (current);
  test seeds pre-schema and post-schema legacy vouch/tip posts and gets zero
  verify evidence and zero trust; a fresh canonical verify from a bonded
  non-worker key moves trust.
- Merkle root sorted leaves; two independent anchorers write Solana memos; `f`
  recomputes identical `manifest(S)` from either leaf list and union; unanchored
  cairn does not exist; censored cairn lands next window.
- Rate/PoW/stake rules match current SPEC version; stake enters verifier bond
  only via a fresh cairn; retract with k distinct staked verifiers slashes.
- Transport is irrelevant to meaning: same cairn over holo-gw, HTTP and another
  transport dedupes to one canonical id.

**Threats.** Schema squatting/legacy confusion (canonical schema enum + zero
for non-canonical), Sybil with throwaway keys (stake for verify tier; verify
from unstaked keys ignored), spam (PoW/stake/burst limits), anchor censorship
(plural permissionless anchorers, one-window cost), payload tampering (body
content-addressed by sha256; signature binds), worker=self-verify (verifier
distinctness + conflict graph), lease squatting (expiry + skip rule).

### §13 Consensus while everyone forks

**Sound.** Consensus covers only `manifest(S)` = `f(manifest(S-1), all cairns
covered by a finalized anchor at or before slot S)`, pure and versioned; anyone
recomputes; forks free; canonical expert requires result + k distinct staked
verifier verify cairns (not worker's), median score above domain bar, W-slot
challenge window with no upheld retract, m availability attestations answering
§7 challenge, anti-collapse tolerance; forks by kind; nondeterminism tolerance +
median of k; disputes; serving honesty; pinned older slot. Open params k=2,
W=150, m=2, anchor window 1 min (~150 slots) per v4 fold.

**Underspecified / risky.** Anchor checkpoints every M windows and VRF weight
challenge sampling (folded §16) need concrete parameters; median score tolerance
band must be frozen; what counts as "availability attestation" (which key,
liveness window, what if m nodes are the same owner — conflict graph); slash
amount and bounty split β=50% to first upheld challenger; behaviour when anchor
is missing/censored for a window (manifest still advances? no new experts?);
f version activation slot and receipt fields; rule-fork split visibility.

**Acceptance criteria**
- `f` pure/deterministic: same `(prev_manifest, anchored_cairns, slot, params)`
  → byte-identical manifest JSON + sha256 across two independent nodes; test
  order-independence (sorted cairn set), dedupe, null-anchor window.
- Canonical expert evaluation: result + k=2 distinct staked verify keys (never
  worker's owner, graph distance ≥2), median score ≥ bar, W=150 window closed,
  m=2 independent availability attestations + §7 challenge passes, anti-collapse
  tolerance passes; missing any condition keeps expert non-canonical.
- Dispute: retract within W with score + payload; k other staked verifiers siding
  slashes bad verifiers' stake (β=50% first challenger bounty, rest burn) and
  drops expert at next manifest; after W result final unless `f` version
  changes; covering mismatch slashes verifier.
- Fork tests: adapter/retrain new hash + parent, parent stays listed; new base =
  new pool + branch, pools never mix weights; private fork never in manifest;
  rule fork activates at named slot, receipts carry `f_version` + slot, old
  nodes compute old manifest and users see which side served them.
- Nondeterministic eval: reports eval-set hash + tolerance band, median of k;
  §7 challenge runs on pinned CPU/reference kernel for exact hash match.
- Manifest checkpoints every M windows; VRF weight challenge rate chosen so each
  replica challenged ~once per H windows O(E·m/H); anchored receipt batches
  include inclusion proof within one window; withholding slashes.
- Serving honesty: request/receipt names manifest slot + `f` version; node with
  mismatched weights fails §7 and loses trust; user can pin older slot.
- Conflict graph recomputable from declared owner registration, co-signing, and
  Solana funding source; behavioural edges excluded; sampling stake-weighted at
  distance ≥2 from node and expert owner.

**Threats.** Manifest split from ordering (anchor only finalized Solana memo;
union dedupe), verifier collusion (distinct keys, conflict graph, seeded
sampling, stake-weighted, covering mismatch slashed), availability faking
(m independent attestations + challenge), score drift (tolerance band + median),
retract censorship (open challenge + bounty β), anchor censorship (plural
anchorers, at-most-one-window cost), rule-fork confusion (f_version + slot on
receipts), replay-of-old-chain (finalized anchor cutoff).

### §14–§19 folded later sections (v0.7–v0.50, from SPEC_PLAN §9–§40)

- **§14 Fitness** — fitness = verified_quality × demand_share; Darwinian map
  (organism=expert hash, reproduction=fork/retrain with parent, inheritance=
  lineage royalties, selection=next manifest routing share, death=decay 0 after
  N epochs stays listed/revivable, niche=domain bucket+pool). Acceptance:
  verified_quality zero → unroutable regardless of earnings; ρ=10% exploration
  UCB; s_max=25%; δ=1 parasite fork; eval rotation; verifier seeding; Sybil =
  stake only (later v0.22: no PoW). Threat: Goodhart on the eval set → rotation
  + fresh held-out seed + slash; collusion → conflict graph + seeded sampling.
- **§15 Deployment checklist (live)** — signed X-Holo-Receipt on a real request
  probe recorded in `results/rebuild_gates.json`; receipts in anchored batch
  within one window; live spot-check audits firing at p_audit; offline sims
  never count; HF/GitHub pushed after every gate change. Acceptance: checklist
  JSON with all live items false/true honestly, and a non-gate invariant test
  proving offline sims cannot flip them. Current honest state in this bundle:
  checklist file not present; REPORT claims gates 1–5 + 7 PASS self-run, gate 6
  measured/dropped, no outside verifier, coin not minted. Day-one audits do not
  run when only one owner's keys exist.
- **§16 Complexity + 5 scaling fixes** — client global hop on pooled layer-0
  embeddings (not base), Merkle-leaved trace root-only receipt, ANN+sample drift
  check O(E log E), manifest checkpoints every M windows, VRF-sampled weight
  challenges; keep A ≤ ~d/10 per node. Acceptance: measured overhead at
  A=10/100/1,000 and T=1024 against the table; audit replay adds ~p of compute;
  prototype storage O(E·L·d) budget checked.
- **§17 Comparison / truth** — one current state, one-hit scoreboard; no spec
  row live unless evidence; "HoloIO today" column honest (5.25M + 14.37M, local
  Macs + AMD, no outside x402 buyers). Acceptance: claims lint + dated evidence
  links; never claim frontier win without family-scored published run.
- **§18 Coin** — HOLOIO bond/work token, not required to buy a call, φ=20% USDC
  fees to verified work, κ=50 kickback sizing, p clamp [1%,10%], x402 HOLOIO
  discount, slashes burn with β=50% challenger bounty; launch order devnet test
  mint → Gate 1 live → pump.fun. Acceptance: zero dev-buy checkable in create
  tx; coin integral only with outside verifier AND 7 days pool trades (TWAP
  exists); until then no domain lists, no f spot fallback; never claim token
  exists/minted when it does not.
- **§19 Model ladder** — ~3× params per rung, one at a time; published only if
  beats previous rung on fresh seed with wider/equal task coverage, exact replay
  on ≥2 hardware families (Apple Metal + AMD Vulkan), served with Ed25519
  receipt/model_sha in `/v1/models`, key+model_sha pinned in Solana memo via two
  RPC witnesses, HF+GitHub pushed same window. GPU trains only; eval/replay on
  Mac+AMD; Cherry build machine only, never published endpoint, deleted before
  next rung, kill if log empty 15m. Acceptance: rung gate JSON + replay logs;
  transport failure retried, not counted as mismatch unless bytes differ.
- **§2.9 tightened (v0.9)** — beacon = H(finalized slot hash at anchor_slot+D),
  D=32, threshold VRF committee t/n=3/5, stall fallback doubles p_audit; stake
  sizing κ=50 × 7-day median fee_ref / p_audit × 2, lockup ≥ W+2D+window;
  inclusion/withholding slash; canonical CBOR trace; conflict graph; audit
  confidence ≥100 seeds. Acceptance in §2 above; threat: committee stall
  (fallback), fee_ref manipulation (7-day median, on-chain value), bribe
  cheapness (stake floor scaled to kickback cap), withholding (signed receipt
  proof), trace ambiguity (canonical CBOR field order).

---

## 3. Cross-cutting threats and mitigations

| Threat | Attack | Control in SPEC | Residual risk | Mitigation / acceptance test |
|---|---|---|---|---|
| **Privacy** | Raw prompts leak via logs, manifests, cairns, or shared training; personal data re-identified | §0 off-chain default; §3 PII strip/opt-in; §4 private domain | PII strip not deterministic; deletion path missing; operators can read logs | Redaction receipt + no-raw-prompt log test; hash-only cairn body; encrypted personal payload; deletion receipt; opt-in hard reject when absent; ingest test asserts no raw prompt in logs/cairns/manifests |
| **Anti-collapse** | Closed LLM loop collapses meaning; market feedback reinforces | §8 external evidence only; track diversity vs held-out external sets | No metric/threshold/stop trigger; small pools | Define embedding entropy + n-gram novelty with CI; diversity condition in `f`; stop trigger + retrain gate; synthetic collapse test trips alarm; market traffic never ground truth |
| **Trust** | Paid volume buys trust; EMA gaming; wash trading | §0/§6 trust EMA of verified-correct only; decay N epochs; fitness = verified_quality × demand_share | EMA params undefined; bootstrap; demand share could influence allocation | Freeze EMA params in schema; paid-but-wrong test; zero verified calls → weight 0 stays listed; demand_share only allocates; min verified calls; integer splits with conservation test |
| **Gating** | Unverified/hijacked expert routes traffic; prototype hijack; quantized artifact enters | §2 gate before trust; §3 reject quants/base mismatch; §2.6 normalization + GenKnowSub + s_max=25% | General adapter unowned; stale prototypes; local hop discretion | Pinned general adapter hash in manifest; prototypes keyed by expert hash + ANN drift check; gating unit test zero trust → zero route; s_max and exploration caps tested; quantized/base-mismatch rejects tested |
| **Spot check** | Rail-picked/bribed node escapes audit; verifier colludes; withholding receipt; GPU drift false slash | §6 slot-hash-seeded sample on reference node; mismatch slashes; folded VRF after commit, canonical CBOR trace, conflict graph distance ≥2, stake-weighted sampling, inclusion/withholding slash, tolerance band, committed batch | Audit rate too low at 1%; committee stall; day-one only one owner → no verifier assignable | p_audit 1%/10%, catch prob 1-(1-c·p)^N; D=32 beacon + 3/5 committee + stall doubles p_audit; ≥100 seed catch-time distribution; honest node zero-slash through noise/disputes; signed unanchored receipt = withholding proof; conflict graph recomputable edges only; verifier covering mismatch slashed |
| **Canonical weights** | Node serves different/stacked weights or relays; PoW misread as proof | §7 slot-seeded challenge, temp 0, top-k logit hash at fixed layers, pinned reference kernel; REBUILD v0.2: PoW = Sybil cost/anchor only; w24 dropped header rule | Relay to honest node; kernel mismatch; challenge cost at scale | Pinned CPU reference exact hash; multiple slot-derived prompts; latency bound or TEE (relay caveat explicit); VRF-sampled challenges O(E·m/H); header rule stays dropped unless cost scales; external verify cairns required for execution row |
| **Bribery / router capture** | Serving node steers to expert paying kickback | §2.9 client-signed global hop; commit-before-audit; VRF audit; bribe-sized stake (κ=50, lockup W+2D+window); open challenge β=50% bounty | p_audit low; stake valued in SOL/HOLOIO may be volatile; client adoption | Client SDK signs global hop; trace Merkle root committed in next cairn anchor; audit seed from later finalized slot + committee VRF; stake floor ≥ kickback_cap/p_audit ×2; lockup; 100+ seed bribe sim catches 5% off-trace with honest zero slashes; open challenge pays first upholder β |
| **Sybil / spam** | Fake verifiers, cairn spam, forged availability | §12 stake/PoW (v0.5) → v0.22 stake-only; verifier distinctness; conflict graph; lease | Day-one stake cheap; v0.5 vs v0.22 rate rules diverge | Current-version-only rule + migration test; stake enters bond only via fresh cairn; unstaked verify ignored; lease expiry; rate limits/burst; conflict graph funding-source edges |
| **Parasite fork / Goodhart** | Copy parent, tweak eval, capture routing; overfit public eval | §14 δ=1 parent-eval beat; eval rotation; lineage royalties; held-out fresh seed | Parent eval is own metric; shared eval leakage | δ=1 beats parent on parent's eval else no share/royalty; rotate eval sets + 13-gram contamination dedup; lineage kept forever; parasite-fork test in first-test add-on |
| **Schema/legacy confusion** | Old vouch/tips or qwg/cairn/0 treated as verify | v0.22 `holo/cairn/1` canonical; REBUILD v0.2 f reads only canonical schema; test seeded legacy posts score zero | Two schema names in docs (`qwg/cairn/1` v0.5 vs `holo/cairn/1` v0.22) | Explicit schema migration rule in manifest/f; test old vouch/tip/qwg/cairn/0 → zero verify evidence/trust; control fresh canonical verify moves trust; docs state legacy vs current clearly |
| **Rule fork / split** | Different `f` versions silently disagree on manifest | §13 rule fork activates at named slot; receipts carry f_version + slot | Clients may not upgrade; old anchor mismatch | Named activation slot; manifest pinned by f_version; receipt names version+slot; test two f versions produce two manifests and users see which side served them |
| **Gate/claim inflation** | Stub header, offline sim, or RESULT.md counted as live/pass | REBUILD v0.2 named checks + main rerun; §15 live checklist; offline sims never count | Gate claims not in this evidence bundle | Named check command + JSON evidence in gate file; stub = HEADER_ONLY; gate lint blocks "live/verifiable/6 PASS" without JSON; public push after each gate change; deployment checklist live items remain false until deployed |

---

## 4. REBUILD map (the stack is the swarm)

Kept in docs per REBUILD.md / REBUILD_v2.md, with the v0.2 corrections from
STEER_NUDGE.md.

| Running today | Becomes (SPEC term) | Correction / honest scope |
|---|---|---|
| Qwencoin chain | Sybil cost + `expert_hash` anchor only | **Not** serving proof; w24 measured and dropped `expert_hash` header rule (100 experts: 81.65 s/block per-expert-fixed; 0.0064 s/expert aggregate). Spec §7 slot-seeded challenge/logit hash/latency bound on answering endpoint is the serving proof. |
| Qwencoin graph / any transport | Cairn bus: signed posts are cairns (`qwg/cairn/1` v0.5, `holo/cairn/1` current); `verify` is a cairn kind with score+eval-set hash; vouch/tips are social and ignored | `f` reads **only** canonical schema; old vouches/tips/social posts never verify even after schema ships; stake enters verifier bond only via a fresh cairn. |
| aichat.fyi gateway | Router + receipt issuer; `/v1/models = manifest(S)`; `X-Holo-Receipt` carries payment/verification/slot/f | Stub header = HEADER_ONLY, never PASS; live `/v1/models` gating currently slot-pinned signed hash list, `listed: true, canonical: false` (per REPORT, not re-run here). |
| holo-gw x402 gateway | Same receipt schema on paid RPC calls | Gate 1 named URL on holo-gw must return signed replayable receipt; header-only does not pass. |
| staccs/* HF repos | Expert storage; repo commit hash = expert hash; card lineage parent | Quantized repos rejected; base-hash mismatch rejected. |
| hfindex on lt1 | Candidate intake: pull new fine-tunes on swarm bases, Arrow fingerprint, claim cairn | Gate 7 pass self-run; no expert trained/activated/marked canonical yet. |
| holo-agave on chi-1 | Anchor clock: 1-min merkle root memo, reads finality | One independent anchorer is not plural permissionless; two anchorers needed for manifest union test. |
| Old Faithful archive | Frozen eval corpus: fixed slot ranges hashed as named eval sets | Avoids train/test leakage; eval-set hash in verify cairn. |
| FTL Intercomposer | First specialist domain with simulate-as-verify `/verify` | Step 4, parked; offline simulate-as-verify never unlocks audits or execution row; only outside verify cairn counts. |
| Pulse SSE hub | Live cairn mirror (push, not poll) | Transport carries cairns, decides nothing. |
| Arena / humanchat / Skydives / Antigravity / pi | Task sources / personal-lane key / ordinary cairn workers | Workers claim, build, post result cairns like outside agents; no special access. |
| HoloIO-1 / HoloIO-2 | Compiled-lane seed / next rung | HoloIO-1 exact codec ≤64 B + circuits; HoloIO-2 14.37M not exact (394/436 = 90.37% seed 7007); ladder rules §19. |

**Gated order (v0.2):** step N starts only after step N−1 has a **passing named
check** rerun by the main agent, not a `RESULT.md` / exit code. Parked until
prior gates pass: w21, w22, w23, w25; w24 narrowed to cost measurement (done).
Order: (1) receipt headers on aichat+holo-gw → (2) cairn schema + swarm keys +
relays paid → (3) anchor timer on chi-1 → (4) FTL verify (gate = five SPEC §10
first-test checks, naming caveat above) → (5) manifest-driven `/v1/models` →
(6) qwencoin `expert_hash` cost measurement (dropped) → (7) hfindex intake.
Every merged module exposes clean Python/CLI APIs, emits machine-readable JSON
evidence, and has passing tests.

---

## 5. Evidence consolidated in this worker bundle (re-checked from JSON)

These facts are verified directly from JSON by
`holoio/docs_evidence.py` (`python -m holoio.docs_evidence --out
results/docs_evidence.json`), not copied on trust. They justify updating
SPEC.md §1's stale compiled-lane row and the README/REPORT evidence sections.

| Fact | Value | Evidence |
|---|---|---|
| Clean checkpoint | `model.safetensors` sha256 `4cad7640…f5b9f`, 79 tensors, metadata `step=15500`, format `holoio-1` | header of `model.safetensors` |
| Held-out exact | 276/276 (100%); per-task all exact (7 tasks); target loss 0.00194 nats, token acc 99.98%; ablations pass | `results/eval_final.json` (its metadata still records historical `step=19500` on pre-clean ckpt; weights unchanged) |
| Unit/organ suite | 8/8 sections; 48 hash vectors, real tor acceptance, 30 scapy packets, hologram/deltaram/runtime parity 8/8, no forbidden imports | `results/unit_tests.json` |
| Live Tor v3 onion HTTP | hostname `htgsihh7zgzwdacexf6qg3mgcrmt3cybpq2a6hpoq5ztqvixmvfsolyd.onion`, tor 0.4.9.8, bootstrapped 100%, HTTP **200** in **4.17 s** (`4.169657 s`), mac1 daemon step 15500, live circuit | `results/e2e/tor_live_onion_http.json` |
| Tor identity acceptance | AMD NumPy daemon identity accepted by real tor (offline `DisableNetwork` identity check), same hostname | `results/e2e/tor_remote.json` |
| Live BitTorrent swarm | 3 live live-peer handshakes (Ubuntu 24.04.5 ISO 1 peer; Sintel 2 peers), 25 peers tried, all 3 handshakes 68 bytes, info-hash echo ok, from AMD NumPy daemon handshake | `results/e2e/live_bittorrent_swarm.json` |
| AMD raw socket | 46-byte raw IPv4+UDP `HOLOIO-RAW-WIRE-OK` sent via Windows raw socket, received by UDP receiver from `127.0.0.1:40001` (`success: true`) | `results/e2e/amd_raw_socket.json` |
| AMD Vulkan GGUF | all 6 tasks exact; 170.1–1,073.8 gen tok/s; 20/20 burst in 0.756 s = 26.47 req/s, 608.8 gen tok/s | `results/e2e/amd_vulkan_bench.json` |
| xMemory | 100% accuracy vs 63.9% best flat RAG (hybrid k5, exact 63.89%); state queries 100% vs 27.8%; 35.8 vs 101.4 avg context tokens (top-down vs best RAG; backbone 22.6); 2.83× / 4.49× throughput-equivalent; 36 queries, 83 messages, 2745 tokens; synthetic stream | `results/xmemory_bench.json` |
| Cluster E2E | mac1 13/13 (MLX), mac2 13/13 (MLX), amd 13/13 (NumPy); `all_nodes_ok=true`; cross-node onion hostname identical | `results/e2e/cluster_main.json` |

**Honest limitations of this consolidation.** Tor hidden-service fetch is local
(`DisableNetwork 0` hidden service on localhost; no onion left running); the
BitTorrent result is handshake-level (3 completed handshakes, peer-wire reads
timed out, no piece download); the raw socket test received one packet on
loopback (second attempt to 192.168.2.10 sent 46 bytes, no receive recorded);
xMemory is a synthetic agent-memory stream with a deterministic extractive
reader (not LoCoMo/PerLTQA); AMD Vulkan GGUF is a 5.25M byte model with token-ID
prompts; eval metadata step 19500 vs clean metadata 15500 is an arithmetic slip
with identical weights; no live `results/rebuild_gates.json`,
`results/deployment_checklist.json`, or outside verifier evidence is present in
this worker bundle.
