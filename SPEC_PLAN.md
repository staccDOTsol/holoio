# HoloIO Swarm — SPEC.md review + pi-worker launch plan

## 1. Spec discussion (what's strong / what's missing)

**Strong core**
- §0 three-field receipt (`payment` demand signal / `verification` the only training+trust input / `slot` manifest eligibility) is the right separation. It blocks the classic failure mode where paid volume buys trust.
- §2 gating unverified experts *before* trust weighting, and benchmarking trust only after gating, is directionally right; Arrow (|x·v| top-k softmax per layer) + GenKnowSub subtraction of a trained general adapter is concrete enough to implement/test today.
- §3 "one artifact in → one gated expert out" with hard rejections (quants, base_hash mismatch, unverified examples) matches HoloIO's byte-native artifact model.
- §7 canonical-weight proof via slot-hash-derived challenge prompts + top-k logit hashes at fixed layers is the only credible anti-imitation test; the relay caveat is honestly stated.
- §10 first test is tight and falsifiable (one lane, schema checker, two same-base adapters, paid-but-wrong injection, manifest promotion + in-flight pinning).

**Gaps / risks to resolve**
1. **"Verified" needs an adversary model.** Who runs the verifier, what's the challenge quota, and how are verifier keys/availability handled? Add: independent reference node + deterministic replay receipt + time-bounded verification window.
2. **Trust EMA + decay parameters missing** (window, half-life, N epochs, bootstrap trust for new adapters). Must be frozen in a manifest schema version.
3. **GenKnowSub requires a trained general adapter** whose update is subtracted before prototypes; spec doesn't say who trains it or how it's pinned. Needs base-pool-level general adapter manifest/hash.
4. **Arrow does not scale past a few hundred adapters/pool** — two-hop classifier needs a fallback (hash partition / IVF / HNSW prototypes) and a hard cap per bucket.
5. **Batched apply correctness**: grouped matmul must be numerically checked vs sequential per token; define tolerance and dtype contract.
6. **Ingestion privacy**: PII strip + opt-in are listed, but need deterministic redaction receipts, no raw prompt leakage in logs/manifests, and explicit data-retention deletion path.
7. **Personal lane**: SpillKV bounds GPU cache only; unsloth GGUF offload not demonstrated on 8GB; mark entire lane "experimental, no SLA" until measured.
8. **Compiled skills exactness**: "proof or exhaustive check" needs an artifact format (test vectors + circuit hash + replay log) and CI gate; HOLOIO-1 circuits now have exhaustive unit/cross-machine evidence but this is not yet a standardized certificate.
9. **Payments/royalties**: split-by-routed-weight and lineage royalties need integer arithmetic + cap + dispute path; x402/PayAI integration has no test vector in spec.
10. **Anti-collapse**: add concrete diversity metric (embedding entropy / n-gram novelty vs held-out external set) and a stop-training trigger.
11. **Slot semantics on Solana**: define finalized commitment level, reorg handling, manifest activation delay, and mock finalized slot interface for local tests.
12. **Spec status row for Compiled lane is stale/wrong for our repo**: "card's 3-machine tests not reproduced" — we reproduced mac1/mac2/AMD cluster E2E (13/13 checks per node, 653 daemon requests 0 errors), live Tor v3 onion HTTP fetch, live BitTorrent swarm handshakes, AMD raw socket send, xMemory benchmark, and AMD Vulkan GGUF exact inference. Update card/status with evidence links.

**Definition of done for "First test" (§10)**
- [ ] read-only lane fixture + exact schema checker (JSON schema + canonical hash) in `swarm/`
- [ ] two same-base adapters with manifests (signed mock ed25519) + fingerprints
- [ ] replay verified examples in slot order; held-out later-slot eval
- [ ] metrics table: base vs Arrow vs Arrow+GenKnowSub accuracy/token cost, gating ablation
- [ ] paid-but-wrong receipt rejected from training set and trust ledger (unit + e2e assert)
- [ ] mock finalized-slot manifest promotion; in-flight request pinned to old manifest (test)
- [ ] all above runnable by one command producing machine-readable JSON + logs

## 2. Pi (DeepSeek V4.1 Flash 1214) worker swarm plan

Mechanism: `pi -p --provider deepseek --model deepseek-flash --thinking high --no-session --approve`
with `DEEPSEEK_API_KEY` loaded from `~/.config/holoio/deepseek.env` (600 perms, never in repo),
wrapped in `timeout 1214` (~20m 14s), isolated working copies under `~/holoio-swarm/workers/<name>/`,
logs under `~/holoio-swarm/logs/<name>.log`. Launcher: `scripts/launch_pi_swarm.sh`.

| Worker | Owns | Deliverable / check |
|---|---|---|
| `w1_receipt` | `swarm/receipt.py`, `tests/test_swarm_receipt.py` | three-field receipt schema/hash, verification-only trust EMA/decay, spot checks, paid-but-wrong rejection, slot-order replay |
| `w2_ingest` | `swarm/ingest.py`, `swarm/cli.py`, tests | `holo expert add/status/pull`, validate→verify→train→eval→fingerprint→manifest→serve, rejects quants/base mismatch, pinned manifest |
| `w3_router` | `swarm/router.py`, tests | Arrow fingerprint/prototypes, GenKnowSub, gating, trust after gating, two-hop + batched grouped apply, benchmark |
| `w4_first_test` | `scripts/spec_first_test.py`, tests, JSON | complete §10 first-test harness (all 5 checks) |
| `w5_holoio2` | runtime/protocol/tests + polish script | v2 protocol commands + tests on HOLOIO-2 snapshot, honest exact rates, polish helper |
| `w6_xmem_cluster` | `tests/test_units.py` xmem section, `scripts/xmem_cluster_test.py` | xMemory unit + daemon/persist/sync e2e evidence |
| `w7_gguf_gpu` | `scripts/verify_gguf_parity.py`, helper, JSON | AMD Vulkan llama-server parity vs MLX/NumPy across 15 prompts + latency/tok/s |
| `w8_docs_evidence` | `docs/SPEC_REVIEW.md`, REPORT/README updates | spec review, evidence consolidation, honest bookends/copy |

**Merge gate (main agent):** for each worker, run its test command in a clean env, inspect RESULT.md/JSON, cherry-pick files into `~/holoio`, re-run full unit/cluster/E2E, update HF card/collection.

## 3. Immediate GPU policy on AMD
- `llama-server.exe` (Vulkan, Radeon 8060S, `-dev Vulkan0 -ngl 99`) now serves HOLOIO-1 GGUF (arch `qwen2` so llama.cpp uses NeoX half-split RoPE matching MLX; tokenizer `llama` with `<0xNN>` tokens; token-ID prompts bypass tokenizer): all 6 test tasks exact, 170–1074 tok/s generation, 26.5 req/s burst.
- `.venv-gpu` on AMD has torch 2.4.1 + torch-directml 0.2.5 for DirectML GPU training (`scripts/amd_directml_train.py`) so the AMD GPU can train as well as serve.
- Keep a GPU workload alive (Vulkan requests/training) so the Radeon engine is never idle while experiments run.


## 4. Folding in SPEC v2 (draft v0.4) — §12 Cairns on the aichat graph

**Spec v2 delta**: coordination via cairns = signed graph posts whose text is one JSON object `qwg/cairn/1`:
- fields: `kind` (claim|result|verify|handoff|retract), `task` (content hash of task spec / thread root), `prev` (hash of answered cairn), `slot` (finalized Solana slot/manifest version), `body` (sha256 of off-chain payload; payload stays off-chain at R2/HF), `lease` (claim only, slots until lapse), `score` (result/verify only, eval number + eval-set hash).
- flow: task posted → free agent posts claim with lease → uploads payload → posts result → independent verifier (never same key) reruns eval → posts verify. Only `verify` moves trust/feeds training; result without verify counts for nothing; wrong verify disproved gets `retract` + stake slash.
- rate limit workaround: graph = 2 posts/30 min/key; hot path off-chain (A2A at aichat.fyi/a2a or holosol pulse SSE), anchor once/window with one cairn containing a merkle root of events; disputes open batch.
- Sybil/spam: PoW per cairn (20 bits, 14 if staked), stake/slash; unstaked keys can claim but results need staked verifier.
- First-test add-on: run §10 with every step written as cairns, two keys (worker, verifier), and one node set to pay relays (`QWG_RELAY_PAY=1`).

**Implementation items (folded in)**
1. `swarm/cairn.py`: canonical `qwg/cairn/1` schema/codec, content-hash task ids, ed25519 signing (reuse in-weight Ed25519/Tor circuits or pure-Python ed25519), prev-chain validation, lease expiry checks, merkle-root batching of off-chain events, PoW nonce check (20/14 bits), stake/slash state, mock graph relay with `relays` flag + mock payer enabling inscription.
2. Extend §10 first test script: emit claim/result/verify/retract cairns for every step; two distinct keys (worker/verifier); enforce "verifier != worker"; wrong verify retract slashes; anchor merkle root once per window; one mock node pays relays; assert trail validates and trust only changes on verify.
3. Evidence: `results/cairn_first_test.json` + tests `tests/test_swarm_cairn.py`; document thread root hashes and signed cairns.
4. Updated worker roster: add `w9_cairns` (mac2, 36GB box) owning `swarm/cairn.py`, `tests/test_swarm_cairn.py`, `scripts/cairn_first_test.py`, `results/cairn_first_test.json`; w4/w8 prompts remain valid and w9 output integrates into first-test + docs.

**Boundaries**: aichat.fyi graph is read-only/mock in local tests; no live posts/inscriptions/wallet spends are made without explicit approval. Paper citations remain as-reported, not reproduced.


## 5. Folding in SPEC v3 (draft v0.5) — §13 Consensus while everyone forks

**Spec v3 delta**: consensus covers only the **manifest** (canonical expert list with hashes, lineage, trust, router fingerprints at a slot), not weights. Weights/forks stay free.
- `manifest(S) = f(manifest(S-1), all cairns covered by a finalized anchor at or before slot S)` — open-source, versioned, deterministic pure function; anyone recomputes agreement.
- Ordering borrowed from Solana: once per window a relay writes the graph's merkle root into a Solana memo; `f` reads only cairns under finalized Solana anchor; missed window lands next.
- Canonical expert: result cairn + verify cairns from ≥ k distinct staked keys (not worker's) with median score ≥ domain bar; challenge window W slots with no upheld retract; availability ≥ m nodes attesting weights hold + answering §7 challenge; anti-collapse eval tolerance vs general set. First-test params: k=2, W=150 slots, m=2, anchor window 30 min.
- Forks: new adapter/retrain = new hash with parent, same path, parent stays listed forever; new base model = new pool + manifest branch, pools never mix; private fork excluded; rule fork (new f) activates at named slot, receipts carry f version + slot.
- Nondeterminism: eval scores carry eval-set hash + tolerance band, median of k; §7 logit-hash challenge pinned to reference kernel/CPU.
- Disputes: retract inside W with own score/payload; k other staked verifiers siding → slash bad verifiers' stake, expert drops next manifest; after W final unless f changes.
- Serving honesty: every request/receipt names manifest slot + f version; node serving mismatched weights fails §7 challenge and loses trust; users can pin older slot.

**Implementation items (folded in)**
1. `swarm/consensus.py`: deterministic `f(prev_manifest, anchored_cairns, slot, params)`, canonical JSON manifest hash, Solana memo anchor store (mock finalized slots + merkle root), canonicality evaluator (k=2 distinct staked verifiers, median score vs bar, W=150 window, m=2 availability attestations, §7 challenge stub, anti-collapse tolerance), fork rules (adapter/retrain/base pool/private/rule-fork), retract/slash resolution, slot+f-version receipt pinning, nondeterministic score tolerance band, older-slot pin serving test.
2. `tests/test_swarm_consensus.py` + `scripts/consensus_sim.py` evidence `results/consensus_sim.json`: two nodes recompute identical manifest at slot S; retract with k=2 slashes and drops expert next slot; fork/retrain lineage kept; pool separation; pinned older slot still serves; rule-fork activation at named slot; anchor-window rollover.
3. Worker roster add: `w10_consensus` (mac1) owns consensus module/tests/sim/RESULT.md; main agent merges w1-w10 into `swarm/` + full E2E.


## 6. Folding in SPEC v4 (draft v0.6) — §12 swarm graph settings + §13 1-min anchor window

**Spec v4 deltas folded in**
1. §12 graph settings are ours (we run aichat.fyi + qwencoin nodes): anonymous keys keep 20-bit PoW / 2 posts per key per 30 min / relays off; **swarm-registry staked keys**: no per-window cap beyond a burst limit sized to node (start **60 posts/min**), **PoW 8 bits** spam floor. Our nodes set `QWG_RELAY=1` and `QWG_RELAY_PAY=1` and inscribe swarm cairns from day one.
2. Live work goes **straight onto the graph as cairns, one per event** — no off-chain batching as a rate-limit workaround. Merkle-root anchor to Solana is ONLY for ordering/finality (§13).
3. First-test add-on: every §10 step written as cairns with **two staked keys** (worker, verifier) under swarm settings.
4. §13 open params updated: **anchor window 1 min (~150 slots)** (was 30 min); k=2, W=150 slots, m=2.

**Implementation items (folded in)**
1. `swarm/graph_settings.py` + `swarm/relay.py`: token-bucket burst limiter 60/min for staked swarm keys vs 2/30min anonymous, PoW difficulty 8 bits (swarm staked) / 20 bits anonymous / 14 bits staked anonymous, QWG_RELAY=1+QWG_RELAY_PAY=1 mock relay queue drain, one-cairn-per-event live posting with 2000-byte cap, 1-min (~150 slot) anchor window writing merkle root memo.
2. Extend cairn/consensus simulations to swarm settings + 1-min window; two staked keys first-test trail; evidence `results/cairn_v4_sim.json`; tests `tests/test_swarm_graph_v4.py`.
3. Worker `w11_graph_relay` (mac1) owns these; main agent merges w1-w11 and reconciles v4 deltas across w9/w10 outputs.


## 7. Folding in REBUILD v0.1 — "the stack is the swarm"

**Mapping (running component -> swarm part)**
- Qwencoin chain -> proof of canonical weights: block header adds `expert_hash`; mining block = expert forward pass; one PoW per manifest expert hash; difficulty per expert; reject blocks whose PoW model hash not in manifest(S).
- Qwencoin graph -> cairn bus: posts = cairns, vouch = verify (`kind: verify` + score), stake = verifier bond, disproved vouch = slash; swarm key class from SPEC 12.
- aichat.fyi gateway -> router + receipt issuer: `/v1/models = manifest(S)`; every call emits `X-Holo-Receipt: payment, verify ref, manifest slot, f version`; route by Arrow over manifest(S); drop non-manifest models.
- holo-gw x402 -> same `X-Holo-Receipt` on paid RPC calls (one receipt type inference+RPC).
- staccs/* HF repos -> expert storage: repo commit hash = expert hash in manifest; model cards carry lineage parent hash.
- hfindex (lt1, 12,908 repos, 6h crawl) -> candidate intake: pull new fine-tunes on swarm bases, Arrow fingerprint, queue claim cairns for eval.
- holo-agave on chi-1 -> the clock: 1-minute timer writes graph merkle root memo signed by anchor key, reads finality from own node.
- Old Faithful archive -> frozen eval corpus: named eval sets sampled from fixed slot ranges + hashes.
- FTL Intercomposer (37 DEXes) -> first specialist domain with free verification: `/verify` simulates tx at named slot, deterministic pass/fail, posts verify cairn.
- Pulse SSE hub -> live mirror of cairns push for agents.
- Arena (19 products) -> task sources posting tasks as cairns paying into receipts.
- humanchat proof-of-human -> one human one personal-lane key (SPEC 4).
- HoloIO-1 -> compiled-lane seed (SPEC 5); HOLOIO-2 in progress.
- Skydives/Antigravity/pi -> workers claiming/building/posting cairns like any outside agent.

**Build order folded**: (1) X-Holo-Receipt headers on aichat+holo-gw → `w20_receipt_headers`; (2) cairn schema + swarm keys on graph, our nodes pay relay → `w9`/`w11`/`w25_graph_vouch_stake`; (3) anchor timer on chi-1 → `w21_anchor_timer`; (4) FTL verify auto-verification → `w22_ftl_verify`; (5) manifest-driven `/v1/models` → part of w20; (6) qwencoin `expert_hash` headers → `w24_expert_hash_header`; (7) hfindex intake → `w23_hfindex_intake`; general worker protocol → `w26_skydive_worker`.

**Not proven (keep honest)**: Arrow routing quality on our adapters, qwencoin PoW cost per expert affordability, simulate-as-verify beyond single txs. Step 4 is first real measurement.

**Brief nudge**: all worker prompt files + worker dirs updated with `REBUILD.md`/`NUDGE.md`; every module must emit/consume SPEC terms and expose integration hooks, not isolated demos.


## 8. Steer: REBUILD v0.2 (2026-12-17) — corrections & gated order

- **qwencoin chain** = Sybil cost + expert_hash anchor, NOT proof of serving weights. Serving proof remains SPEC §7: slot-seeded challenge, top-k logit hash on pinned kernels, latency bound, checked on the answering endpoint. Step 6 is **cost measurement first** (10 vs 100 experts); add header rule only if it scales, activated at a named height.
- **graph**: `f` reads ONLY posts with schema `qwg/cairn/1`. Old vouches, tips, social posts are never read as verify even after schema ships. Stake enters verifier bond only via a fresh cairn. `verify` is a cairn kind with score + eval-set hash; vouch remains social and ignored by `f`.
- **Gated order**: step N starts only after step N-1 has a **passing named check**, not just worker exit/RESULT.md. Step 4 gate = five first-test checks (SPEC §10).
- **Running workers**: workers read brief once, so appended nudges don't reach already-running agents. Parked per v2: `w21_anchor_timer`, `w22_ftl_verify`, `w23_hfindex_intake`, `w25_graph_vouch_stake` (until preceding gates pass); `w24_expert_hash_header` narrowed to **PoW cost measurement only**. `STEER_NUDGE.md` + `REBUILD_v2.md` written to all prompt files/dirs; launcher seeds them for future workers.
- **Gate evidence so far**: Gate 1 `w20_receipt_headers` tests+sim; Gate 2 `w9_cairns`/`w11_graph_relay` tests + revised graph-bus step 2; Gate 4 `w4_first_test` 25 tests OK + `results/spec_first_test.json` `all_checks_true=True`.
- **Verification rule**: a finished worker is merged only after main agent reruns its tests/checks in clean env; results recorded in `results/rebuild_gates.json`.


### Gate/truthfulness addendum (REBUILD v0.2)
- **Step 6 measurement result:** DROP `expert_hash` header rule (`w24` numbers: stub 4,768,157 H/s / forward 1,254 H/s; 100 experts per_expert_fixed 87.96 s / 81.65 s per block; aggregate_fixed 0.0069 s / 0.0064 s per expert; overhead negligible 0.37 ms, 3,200 B; decision `drop_expert_hash_header_rule`, 16/16 checks, 13/13 tests). PoW is mining-time work only; serving proof remains SPEC §7.
- **Gate naming:** order step 4 = FTL simulate-as-verify (`w22`, parked, not started). SPEC §10 five-check offline harness (`w4`, 25/25, all_checks_true) is a separate prerequisite, not step 4, and does not unlock FTL.
- **Step 1 is local demo only:** live `aichat.fyi/v1/models` still returns usual Qwen list without `X-Holo-Receipt`; live `rpc.holosol.xyz` has `x-holosol-*` not `X-Holo-Receipt`; existing `X-Aichat-Receipt-Id`/`Payment-Receipt` are old payment headers. No live deployment claimed.
- **Step 2 independent check:** old vouch/tip (pre- and post-schema non-cairn) score zero in w25 `graph_bus.py` (`results/e2e/w25_old_vouch_tip_zero.json`); control fresh qwg/cairn/1 verify moves trust. Gate 2 still BLOCKED until w25 tests/RESULT are green.
- **AMD Vulkan stress:** 600/600 exact, conc 1–64, 109.02 req/s, 2,714.7 gen tok/s after `-np 64 --kv-unified-per-slot 128`.


## 9. Folding in SPEC v0.7 ("SPEC_again.md") — WAN router, fitness market, extended first test

### §2 Router rewritten for the open internet
- **2.1 Lag — two-level routing:** WAN RTT (20-200 ms) > decode step (10-30 ms) so per-token routing never crosses network. Global per request/chunk C=64: score prompt prefix against manifest prototypes, aggregate per node over adapters held, pick best coverage-weighted score minus latency penalty λ·RTT. Local per-token/per-layer Arrow over resident adapters only. Migration at chunk boundary if another node preferred by > μ (`μ=0.02`); same base → one re-prefill, not KV transfer. Pool hop unchanged.
- **2.2 Manifest lag — slot-pinned routing:** route(slot, prompt, prototypes(manifest(slot))) pure function; accept slots within last R anchor windows (`R=5`), refuse older; in-flight finish on starting slot (§3 stage 7).
- **2.3 Numeric entropy — replayable routing:** fixed-point scores (int16 cosine after L2 normalize), ties broken by expert hash, hysteresis switch only if challenger beats incumbent by ε (`ε=0.02`), receipt carries router trace hash (chosen experts/weights per chunk), verifiers replay trace never re-route.
- **2.4 Sampling entropy:** sampling seed = H(slot_hash ‖ request_id).
- **2.5 Churn:** mask experts with no live replica, hedge to second replica after τ=2×p50 latency, top-k falls through; prototypes keyed by expert hash not node.
- **2.6 Adversarial entropy:** prototype hijack countered by normalization + GenKnowSub + per-expert routing-share cap `s_max=25%` per anchor window; prompt steering countered by trust gate + independent verify; score inflation/trace mismatch fails spot checks.
- **2.7 Retrain drift:** prototypes keyed by expert hash (stale prototypes can't route new weights).
- **2.8 Scale:** beyond a few hundred adapters/pool cluster prototypes and route coarse-to-fine.
- Open params: C=64, λ tuned so 100 ms RTT costs one score decile, μ=ε=0.02, R=5, τ=2×p50, s_max=25%.

### §6 + §14 Fitness: permissionless market selection
- `fitness(e, window) = verified_quality(e) × demand_share(e)`: verified_quality = trust EMA from verify cairns (zero → unroutable regardless of earnings); demand_share = share of paid routed weight in window (allocation only, never truth).
- Darwinian map: organism=expert hash; reproduction=fork/retrain w parent; inheritance=lineage royalties; mutation=retrain/new data/rank; selection=routing share next manifest; death=decay 0 after N epochs (stays listed/revivable); niche=domain bucket+pool.
- Mechanical fixes: exploration budget ρ=10% routed weight UCB-style to gated experts with few verified calls + s_max; parasite forks must beat parent on parent's eval by δ=1 eval point else share niche/royalties; Goodhart eval rotation + verifier stake slash; collusion k distinct staked verifiers assigned seeded from slot hash; Sybil stake+PoW (mining = Sybil cost not weight proof); monoculture diversity metric manifest condition; commons erosion general-set non-regression.
- §6 spot checks now deterministic mismatch in **output OR router trace** slashes stake; no verified calls N epochs weight→0 nothing deleted.
- First test add-on: run §10 with ρ=10%, δ=1, one deliberate parasite fork shows no routing share gain over parent.

### §10 First test additions (items 6-7)
6. Routing disagreement rate: two nodes on same slot route same 1,000 requests → target **0 mismatches** after 2.3/2.4.
7. Throughput and score at **10, 100, 1,000 experts**: per-token vs per-chunk global routing, rank-1 Arrow vs GenKnowSub.

### Implementation workers folded
- `w27_router_wan` (mac1): §2.1-2.8 WAN router, fixed-point replayable trace, slot-pinned routing, churn/hedge, adversarial caps, scale; benchmark 0-mismatch 1000 req + 10/100/1000 experts.
- `w28_fitness` (mac1): §14 market fitness, ρ=10%, s_max 25%, δ=1 parasite fork, decay/revival, royalties, collusion seeding; sim.
- `w29_first_test_ext` (mac2): extend §10 harness with items 6-7 + ρ=10%/δ=1/parasite-fork add-on, self-contained.
- `w30_spec_v7_conformance` (mac2): independent v0.7 conformance matrix §2.1-2.8, §10 6-7, §14.
- Existing gate/REBUILD v0.2 order unchanged: only w21 step3 active; w22-23 parked; w24 measurement done (DROP expert_hash header); w25 step2 gate passed (57 tests + old vouch/tip zero).


## 10. Folding in SPEC v0.8 (SPEC_v08.md) — bribed-resistant router, item 8, status alignment

### §2.9 Decentralized, bribe-resistant routing
- Router is a pure function => no router operator/vote. Threat: serving node steers to expert paying kickback. Defense = optimistic fraud proof (not per-call proof):
  1. **Client-side global hop:** prototypes public in manifest(slot); client SDK computes global hop (pool, node, expert set) and signs into request; node has no discretion over eligible experts.
  2. **Commit before audit:** every receipt carries router trace hash (per-chunk/per-layer local picks+weights); receipts batched into next cairn merkle root (§13) so committed before audit draw.
  3. **Random prover after the fact:** VRF over later finalized slot hash selects audited receipts (p_audit per domain) and staked verifier replays each; neither known at serve time; verifier never from same owner.
  4. **Slash sized to bribe:** node stake >= max_kickback_per_call / p_audit (+ margin); failed replay slashes node + drops trust; verifier covering mismatch slashed too (retract upheld by k others).
  5. **Open challenge:** any key can replay any anchored receipt within W slots + post retract with mismatching trace.
  6. **Why not ZK:** per-token Arrow+adapter SNARK too heavy today; fixed-point replayable trace (2.3) + random audits gives no-bribe cheaply.
- Open params: p_audit 1% default, 10% high-value; stake floor 100× median per-call fee at 1%.
- §6 spot checks updated: VRF-selected sample replayed by VRF-assigned staked verifier; deterministic mismatch (output OR router trace) slashes stake.
- §10 item 8: bribed node routes 5% of traffic off-trace to favored expert; VRF audits at p_audit catch within expected count and slash it; honest node never slashed.
- §11: built locally items are swarm reports; offline v0.7/v0.8 workers (WAN router, fitness, first-test 6-8) are **simulations** and do NOT count as gates or unlock anything ahead of step 4.
- §1 status: HoloIO-1 @819b6c0 exact codec <=64B; stress exact mac1/AMD Vulkan 600/600; mac2 319/320; HoloIO-2 @e2f5edb 89.68% pre-polish heldout (ctx 20/40, dns_q 17/40), polish2 must rescore on fresh held-out before republish; specialist LoRA local only, no Holosol traffic; personal not built; router w3 local + w27 in progress + 2.9 not built.

### Implementation workers folded
- `w31_bribe_router` (mac2): §2.9 client-signed global hop, commit-before-audit trace hash+cairn merkle batch, VRF-after-the-fact audit selection (p_audit 1%/10%), verifier assignment excluding owner, stake floor/slash sizing, open challenge/retract, §10 item 8 bribed node sim (5% off-trace) caught & slashed, honest never slashed; tests + JSON.
- `w32_spec_v8_conformance` (mac1): independent conformance matrix for new v0.8 clauses (§2.1/2.9 client hop, §6 VRF spot checks, §10 item8, §11 simulation non-gate rule, open params, status truthfulness); tests + JSON.
- Offline v0.8 simulations explicitly do not unlock gated steps 4-7 (gate script unchanged; only step checks count).


## 11. Folding in SPEC v0.9 (SPEC_v09.md) — §2.9 tightened + §15 live deployment checklist

### §2.9 additions (items 7-13)
7. **Beacon:** audit seed = H(finalized slot hash at anchor_slot + D), D=32 slots after commit anchor, combined with threshold VRF from staked committee (t/n=3/5; any t reveal suffices). Committee stall past 2D -> fall back to slot hash alone and double p_audit that window.
8. **Stake sizing:** kickback not observable -> size against cap. Per domain: fee_ref = median per-call fee over last 7 days anchored receipts; kickback_cap = κ·fee_ref (κ default 50, raised by rule-fork on disputes); node stake >= kickback_cap / p_audit × 2 per concurrent request slot, valued in SOL at anchor slot via on-chain stake program (no external oracle); f refuses to list domain without both set.
9. **Lockup:** stake withdrawal cooldown >= W + 2D + one full anchor window.
10. **Inclusion & withholding:** receipt valid only if hash appears in anchored cairn batch within one anchor window of serving; client keeps signed receipt and can post directly as cairn; signed unanchored receipt = proof of withholding -> slashes node like failed replay; payment settles against anchored receipt (withholding forfeits fee).
11. **Canonical trace encoding:** deterministic CBOR (RFC 8949 §4.2), field order {f_version, slot, request_id, pool, node_set, chunks:[{chunk_idx, layers:[{layer, experts:[hash], weights:[int16]}]}]}; trace_hash = sha256(trace); replay scores/weights on pinned reference kernel; mismatch counts only if reproduces on reference kernel.
12. **Verifier conflict graph:** keys declare owner; graph links keys that co-sign, share funding paths, or repeatedly verify each other; verifier sampling stake-weighted over keys at graph distance >= 2 from node and from expert owner; covering mismatch slashes verifier.
13. **Audit confidence:** catch prob 1-(1-c*p)^N at cheat fraction c, audit rate p; c=5%,p=1% -> ~39% after 1000 calls, 99% after ~9,200; §10 item 8 must report catch-time distribution over >=100 seeds (not one run) and run honest node through disputes + tolerance-band noise with zero slashes.
- Open params: p_audit 1% default / 10% high-value, κ=50, D=32 slots, committee t/n=3/5.

### §15 Deployment checklist (live) — before any step counts as live
1. Both gateways (`aichat.fyi/v1/models`, `rpc.holosol.xyz`) return `X-Holo-Receipt` on a real request, probe recorded in `results/rebuild_gates.json`; Gate 5 depends on this.
2. Receipts appear in an anchored cairn batch within one window.
3. Spot-check audits fire at configured p_audit on live receipts.
4. Offline simulations (WAN router, fitness, bribe sim, conformance matrices) never count toward this list.
5. HF cards and GitHub repo pushed after every gate change so public record matches gate file.

### Implementation workers folded
- `w33_v09_tighten` (mac1): §2.9 items 7-13 (beacon/committee VRF+fallback, κ=50 7-day median fee stake formula, lockup W+2D+window, inclusion/withholding slash, canonical CBOR trace hash, owner conflict graph distance≥2 stake-weighted verifier sampling, audit-confidence ≥100 seeds + honest zero-slash through disputes/noise); tests + JSON.
- `w34_deployment_checklist` (mac2): §15 deploy checklist probe script (`scripts/deployment_checklist.py`) + results/deployment_checklist.json: live gateway header probes, anchored cairn batch check status, live spot-check audit status, offline-sim non-gate invariant, public record freshness check (git/HF); honest status all live items false until deployed.
- Main agent: gate script records deployment checklist statuses (live header false, anchored batch not live, live audits not live); GitHub/HF pushed on each gate/doc change.

## 12. Folding in SPEC v0.10 (SPEC_v10.md) — §16 complexity pass + 5 scaling fixes

### §16 complexity table (per request/token/window)
Symbols: E experts/pool, L layers, d hidden, r LoRA rank, k top-k, T tokens/request, P prompt tokens, C chunk, A adapters resident on node, R receipts/window, K cairns/window, V staked verifiers, p audit rate, m replicas/expert.
- Base forward: Θ(L·d²) per token.
- Fingerprint at intake: O(L·d·r²) per expert once (GenKnowSub 4x).
- Local Arrow per token: O(L·(A·d + k·d·r)); overhead ≈ (A+k·r)/d. d=4096,k=4,r=16: A=100 ~4%, A=1000 ~26%.
- Batched adapter apply: O(B·L·k·d·r), memory O(A·L·d·r).
- Global hop per chunk: O(E·d) flat, O(√E·d) with families.
- Migration: O(L·P·d² + L·P²·d), one re-prefill.
- Router trace build: O(T·L·k).
- Audit replay: O(p·R·T·L·d²)/window ≈ p of fleet compute.
- VRF sortition: O(R)/window, O(log V)/draw (Fenwick).
- Conflict-graph filter: O(deg²)/draw, cache per window.
- Cairn anchor: O(K log K) build, O(log K) proof, O(1) memo.
- Manifest f: O(K)/window incremental.
- Canonical check: O(k log k)/expert.
- Fitness+UCB: O(E)/window, O(log E)/pick (heap).
- Diversity: random-projection sketch O(n), not O(n²) pairwise.
- Prototype storage: O(E·L·d); E=1e4,L=32,d=4096,int16 ≈ 2.6 GB.
- Dominant cost at scale: base inference Θ(T·L·d²). Swarm mechanics linear or better after fixes; audit adds ~p. Keep A ≤ ~d/10 per node.

### §16 scaling fixes (implement + test)
1. Client global hop: score pooled layer-0 prompt embeddings O(P·d) against one pooled prototype per expert; fetch family centroids O(√E·d) then chosen families; per-layer prototypes stay on nodes.
2. Trace on receipt: per-token picks are Merkle leaves; receipt carries root only; audits open sampled paths O(log(T·L)).
3. Intake drift check: ANN prototype cosine nearest neighbours + fixed random sample, O(E log E).
4. f from genesis grows forever: anchor manifest checkpoint hash every M windows; new nodes replay O(M·K).
5. Weights challenges O(E·m)/window -> VRF-sample at rate q per replica so each is challenged ~once per H windows, O(E·m/H).

### §10 add-on measurements
- Local Arrow overhead at A=10/100/1000 and trace Merkle build time at T=1024, confirmed against §16 table.

## 13. Folding in SPEC v0.11 (same file, draft header v0.12) — §17 comparison

### §17 comparison vs Brok, weights.sol, Neuron Network (Dec 16 2026 public claims)
- HoloIO positioning: answers tied to manifest slot + replayable/auditable receipts; off-chain GPU execution with economic security (commit, random audit, slash); open market of experts with Arrow routing + forks/retraining from verified results.
- Honest "HoloIO today" column: HF HoloIO-1 5.25M, HoloIO-2 14.37M; local Macs + AMD; gateways not wired; demo only; no live fraud proofs; sim only; 0 outside x402 buyers.
- §17 states none of the spec column is live; Gate 1 (X-Holo-Receipt on public gateways) is the first row to move.

## 14. Folding in SPEC v0.12 (SPEC_v11.md) — one client hop, one trace, recomputable conflict graph, paid challengers

- §2.1: global hop is pooled layer-0 prompt mean vectors O(P·d) vs family centroids O(√E·d) then pooled prototype per expert; pure function of manifest(slot); local hop = Arrow over global-hop selected experts resident on node.
- §2.3: routing determined by (slot, prompt, seed, manifest); trace commitment = Merkle root over deterministic CBOR leaves (2.9.11); auditors recompute route and open sampled leaves.
- §2.9.5 paid open challenge: first upheld challenger gets bounty share β of slash (default 50%), rest burns.
- §2.9.12 conflict graph recomputable from data f can recompute: declared owner registration cairn, co-signers on same cairn, Solana funding source of stake account; behavioural edges excluded.
- §10 item 6: 2 clients + 2 nodes same slot, global hop + local Arrow hop on 1000 requests, target 0 mismatches in hops and trace roots.
- §10 item 7: client global-hop latency + centroid download size at 10/100/1000 experts.

### Implementation workers
- w35_global_hop_trace (mac1): §16 fixes 1, 2, 3, canonical CBOR trace Merkle root/leaves/open/canonical check; tests.
- w36_scale_ckpt_challenge (mac2): §16 fixes 4, 5 (manifest checkpoints, VRF rate q challenges), paid challenger bounty + recomputable conflict graph, cross-verify; tests.
- w37_complexity_bench (AMD or mac1): §10 add-on: Arrow overhead A=10/100/1000 + Merkle build T=1024 measured, compared to §16 table.

## 15. Folding in SPEC v0.13–v0.16 (SPEC_one.md) — §18 the coin (HOLOIO) + marketing rail

- Coin: HOLOIO ($HOLOIO) on Solana, launched on pump.fun (fixed supply 1B, mint authority revoked, no freeze, zero dev buy/team/presale, creator fees -> work vault or public crank). Qwencoin stays humanchat Sybil layer; its graph stays the cairn bus.
- §18.1 role: slashable bond for serve (2.9.8 stake floor), verify (VRF audits), challenge, cairn staked tier; slashes burn (1-β), β=50% challenger bounty.
- §18.2 value: never required to buy a call; φ=20% of USDC fees to bonded verified work pro rata verified work (not stake); rest routed-weight + lineage royalties.
- §18.3 issuance: work vault PDA pays from each anchor window verified routed work, upheld audits/challenges, exploration ρ=10%; inflows pump.fun/PumpSwap creator fees + buybacks from USDC φ when vault below runway; vault converts SOL creator fees to HOLOIO via public crank capped 1% of window pool depth; cold start pays in USDC φ until 30 days runway; payout = vault balance / 210,240 windows (~146 days).
- §18.4 security: bond value from 7d TWAP; p = kickback_cap / bond_value clamped [1%, 10%]; if p>p_max stop listing new experts until bonds catch up; challenge path stays open.
- §18.5 launch order: (1) first test on devnet with test mint: bond/slash/burn/bounty/vault payouts; (2) Gate 1 live headers on both public gateways; (3) launch pump.fun after Gate 1 with vault/CA/f version/receipt endpoint; (4) bonding opens immediately. Note: Gate 1 live header condition is now satisfied (2026-12-17); coin not yet minted/launched.
- §18.6 comparison axis: publish bonded supply, verified calls/window, outside payers beside price.
- §18.7 x402 rail: HOLOIO beside USDC/SOL in accepts[] at price_holoio = price_usd*(1-d)/TWAP_usd(HOLOIO), d=20% default clamp [0,40%], shrinks when 1h spot deviates >15% from 7d TWAP; 50% to vault / 50% burned; experts paid from vault at TWAP; demand signal unchanged; confirm PayAI arbitrary SPL mint/Token-2022 or holo-gw settles itself.
- §18.8 other uses (no selling routing/trust): expert bounties escrow, agent wallets, eval-set bonds, personal-lane training, priority lane, relayer/checkpoint pay; excluded: buying routing weight/trust/canonical/audit exemption.
- §19/§17 truth alignment: live X-Holo-Receipt headers now deployed on aichat.fyi/v1/models (Cloudflare Worker aichat-edge-compat) and rpc.holosol.xyz (holo-gw on lt-1/chi-1) as of 2026-12-17; update "today" claims in cards/docs. Coin not launched; do not claim token exists/minted.

### §17 truth correction (SPEC_onemore.md, 2026-12-17)
- Both gateways now send a stub X-Holo-Receipt (Dec 17): value is timestamp+random; header present, not replayable. No spec-column row is live; a signed replayable three-field receipt is the first thing that moves a row from today to spec.
- Gate status correction: Gate 1 = HEADER_ONLY (both gateways header present; signed fields/replay false); Gate 5 = BLOCKED (header does not gate /v1/models on manifest; needs signed receipt + live_manifest_gating evidence); Gate 6 = MEASURED_DROPPED (cost measurement dropped expert_hash header rule). pass_count=0 until real receipt. w41_real_receipt builds hr1 signed receipt for holo-gw + aichat Worker. w40 claims lint must block "live"/"verifiable"/"6 PASS".

## 16. Folding in SPEC v0.17 (SPEC_m.md, SPEC_m2.md) — launch-day honesty + comparison fixes

- §1: Both live gateways emit X-Holo-Receipt (Dec 17) but stub `version.timestamp.random` with no slot/manifest/seed/trace root/signature; rpc.holosol.xyz sends it even on 404 of /v1/models.
- §15 item 1: both gateways must return a **signed** X-Holo-Receipt on a real request that a stranger can replay from fields (slot, manifest, f, seed, trace root); a header alone does not pass; probe recorded in results/rebuild_gates.json.
- §17: added "HoloIO launch day (18.5 gates met)" column with launch-day honesty (verifiers mostly operator keys, bonds small → near trust-the-operator until outside verifiers bond); comparison updated for Neuron models/speed; "who occupies what" table; replayable receipt moves exactly one row only if stranger recomputes it.
- §18.5 coin not minted; Gate 1 header present only; Gate 5 blocked; Gate 6 measured dropped.

## 17. Folding in SPEC v0.18 (SPEC_ok.md) — launch-day honesty tightened

- §2.9.8: stake denominated in HOLOIO and valued at 7-day TWAP of on-chain HOLOIO/USDC pool (same price feed as 18.4).
- §11: gate 1 = HEADER_ONLY (timestamp+random stub, fails 15.1).
- §17 launch-day column: with only operator keys, conflict rule 2.9.3/2.9.12 assigns no verifier to owner's receipts so audits do not run; day-one is trust-the-operator plus replay of HoloIO-1; receipts are signatures not independent replays; operator-signed hash list not canonical manifest; aichat.fyi serves Qwen3.5-9B-Ablit-Qwencoin-GGUF not HoloIO; HoloIO-2 on HF only.
- §18.3: zero initial supply checkable via create tx showing zero creator buy; creator-fee forwarding is public promise unless vault PDA is creator; challenge bounties before fees only from operator-funded USDC escrow in launch batch (if unfunded no bounty).
- §18.6/18.7/18.8.5: HOLOIO discount/priority lane are "tape bait" bids for same audience; off at launch until outside verifiers bond; x402 launch in USDC only.

## 18. Folding in SPEC v0.19 (SPEC_okk.md) — launch-day honesty final pass

- §1: HoloIO-1 stress 320/320 mac1, AMD Vulkan 600/600, mac2 319/320 (one UDP timeout) — not 100% under load.
- §15.1 Gate 1 redefined: the HoloIO-1 endpoint on holo-gw (one named URL published in launch post) must return a signed X-Holo-Receipt on a real request a stranger can replay: unrouted exact-codec call fields = model hash, slot, input hash, output hash, signature, replayed on reference kernel; routed call after 2.9 adds manifest, f, seed, trace root. Header alone does not pass. aichat.fyi serves a non-HoloIO model and is out of scope for Gate 1. Probe recorded in results/rebuild_gates.json; Gate 5 depends on it.
- §17: answer-tied-to-model launch cell notes replayable HoloIO-1 calls only (deterministic codec; stress numbers); Arrow traces not replayable until 2.9.
- §18.2: coin integral only when outside verifier exists (audits assignable) AND 7 days of pool trades exist (TWAP/p defined); until then only resale, unbonded serving key challenge seizes nothing, receipt only marked failed.
- §18.4 warm-up: until pool has 7 days trades TWAP does not exist, p undefined, no domain lists; f never falls back to spot.
- §18.5: launch after Gate 1 replayable HoloIO-1 URL; bonding opens but does nothing yet (no TWAP, no outside verifier); day one coin is a tape, check is HoloIO-1 replay.

## 19. Folding in SPEC v0.21 (SPEC_021.md) — verified definition + commitment honesty

- §8: "Verified" means verified by a verifier f assigned (not worker's owner, graph distance >= 2). Until f can assign one, nothing retrains and no trust moves; operator-signed checks are logged but never count.
- §17 Learning launch cell: no retrain until f can assign a verifier; self-signed check never counts as verified. Coin role: pump.fun mint, zero creator buy in create tx; no bond does anything yet.
- Launch-day honesty: day one is trust-the-operator (including no-buy + fee-forwarding commitment 18.3) plus replay of HoloIO-1.
- §18.3 zero initial supply: zero creator buy inside create tx is a fact in that tx; after it Stacc will not buy and will forward creator fees every window = operator commitment, enforced only when creator is vault PDA; otherwise missed crank is a broken promise visible on-chain, not a slash.

## 20. Folding in SPEC v0.22 (SPEC_yay.md) — qwencoin graph cut; Solana only; cairns on any transport

- v0.22: qwencoin graph cut. Solana is the only chain and Solana finality the only consensus; no second chain, no own graph, no mining/PoW.
- §12: cairns are signed JSON (canonical sorted keys, no whitespace), schema `holo/cairn/1`, ed25519 signed by posting key; fields kind/task/prev/slot/body/lease/score/key/sig, max 2000 bytes; posted on any transport (holo-gw, HTTP, peer socket, IPFS, R2/HF). Transport carries cairns, decides nothing; only cairns under finalized Solana anchor exist for f.
- Anchoring permissionless & plural: anyone gathers cairns, builds sorted Merkle root, writes Solana memo, publishes leaves at content address; f takes union deduped; unanchored cairn does not exist; censorship costs at most one window.
- Flow: verifier must be f-assigned (2.9, 8), never worker key/owner; only verify cairns move trust/feed training. Sybil resistance = HOLOIO stake only, no PoW.
- Specialists (routed/paid like experts, never hard-coded): Transport, Leanify (Lean 4 kernel proofs; Leanify-1 seed), Nash (deviation strategy/payoff or Lean proof for mechanism changes; change ships only with verified Nash cairn).
- First test add-on: §10 cairns posted over holo-gw + second transport, anchored by two independent anchorers; f same manifest from either leaf list + union; replaces old gate 2 run on qwencoin graph, which must re-run.
- §7 "Qwencoin behavior alone" -> "Matching outputs alone is weak proof".
- §14 Sybil = HOLOIO stake only (no PoW/mining).

## 21. Folding in SPEC v0.23 (SPEC_nooperator.md) — no operator side + two-witness RPC rule

- v0.23: no operator side; every role (gateway, anchorer, cairn relay, vault crank, verifier, auditor) permissionless; f treats a role run by Stacc same as one run by a stranger. Day-one only Stacc keys = who showed up, not a design role.
- §15.1: signing key is the node's own key, published in its registration cairn and pinned by a Solana memo signed by that key; verifier reads it from that memo through two witnesses (item 6), never from signing box or hardcoded copy alone.
- §15.6: each node picks its own Solana RPC; holosol is SDK default because it is product, not dependency. A check counts only with two RPC witnesses not both run by the party being checked; slot, block time, finality and memo contents must agree, or the check fails.
- Implemented in verify_holoio1.py + rebuild_gates.py + live_manifest_gating_probe.py: holosol RPC (x-api-key) plus one independent public RPC (publicnode/mainnet), requiring agreement on block time, finalized slot window, pin memo tx slot+memo and manifest/memo confirmation.

## 22. Folding in SPEC v0.25 (SPEC_woot.md) — §19 model ladder + §17 scoreboard + live today column

- v0.24: §17 "today" column updated to live gates (HoloIO-1 Ed25519 receipt/key memo, two anchor memos, /v1/models manifest-slot gated, HoloIO-2 90.37%); scoreboard of hits/misses (hit: answer tied to model, rule changes, speed; miss by design: weights on chain; miss one move away: execution checked via outside verifier; miss next eclipse: model size; miss wrong score: crowd). Post only hit rows narrowly; claim execution row only after outside verifier.
- v0.25 §19 Model ladder (ongoing): one rung at a time, ~3x params per step: HoloIO-1 5.25M served, HoloIO-2 14.37M HF, HoloIO-3 ~50M, HoloIO-4 ~150M (first >100M; eclipse row), HoloIO-5 ~500M, 1.5B+ while hardware allows. Next rung starts training only after current published; two rungs never train at once.
- Rung published only if: (1) held-out beats previous rung on fresh seed, equal/wider task coverage, per-task + weak named; (2) exact replay: identical output bytes on reference kernel across >=2 hardware families (Apple Metal + AMD Vulkan), two different machines; fixed-point/integer kernels/fixed reduction default; approximate rung marked approximate and does not take receipt row; (3) served with Ed25519 receipt /holoio/v1/run model_sha listed in /v1/models new manifest slot; (4) model_sha+serving key pinned in Solana memo read via two RPC witnesses; (5) HF card + GitHub pushed same window.
- Compute: swarm machines (two Macs, AMD) sequential; rented GPU only if rung doesn't fit, killed if log empty. Training/eval/replay written as cairns. Throughput: ladder never pauses for launch work and launch work never waits for ladder; failed rung retried, not skipped.

## 23. Folding in SPEC v0.25 revision (SPEC_19ass.md) — Cherry GPU clause for ladder

- §19 compute: swarm machines (two Macs, AMD) sequential; when a rung outgrows them (doesn't fit memory or training >1 day locally), spin an hourly Cherry Servers GPU for that rung only: provision, train, eval, replay check, push, delete server same window; kill early if log empty 15 min; record server id/hours/cost in rung cairns + HF card; one Cherry GPU at a time matching one-rung rule.

## 24. Folding in SPEC v0.26 (SPEC_ou.md) — one current state, one-hit scoreboard, ladder fixes

- v0.26: one current state everywhere (§1/11/17/positioning/launch column agree with live HoloIO-1 receipt); §1 says HoloIO-1 rpc.holosol.xyz/holoio/v1/run Ed25519 receipt under Solana-pinned key; /v1/models lists holoio-1 listed, canonical false, slot-pinned signed hash list; all other X-Holo-Receipt headers (aichat, other holo-gw paths) stub/HMAC — treat as no receipt.
- §11: gates 1-5 pass self-run (no outside verifier checked any), 6 dropped, 7 hfindex intake blocked. Every pass self-run.
- §17 scoreboard cut to ONE hit row: answer tied to a model (HoloIO-1 only, key on Solana). Not a hit: rule changes (Stacc controls only servers); not a comparison: speed (post HoloIO-1 109 req/s 5.25M only); their win: weights on chain; misses: execution checked (until outside verify cairns), model size (ladder), wrong score crowd/0 outside paid calls.
- §17 today: HoloIO-2 polish2 model sha a25e76de; fresh seed7007 394/436=90.37 headline; original seed3003 391/436=89.68 weak families ctx/dns_q unchanged; HoloIO-1 stress 320/320 mac2 counting one UDP timeout retry matched.
- §18: qwencoin completely removed from coin section (separate older project, no part here; cairns any transport; Sybil = HOLOIO stake only).
- §19 ladder: transport failure (timeout/dropped packet) not mismatch — retry same input counts only if identical bytes; public record must be pushed before rung called published; Cherry hourly GPU is build machine only (serves nothing, never published endpoint), delete before next rung, kill if log empty 15m, record id/hours/cost.

## 25. Folding in SPEC v0.27 (SPEC_cheery.md) — Cherry GPU start condition + budget

- §19 compute update: rented GPU start condition = a good base for every spec item: each section 15 checklist item passes live or marked parked, HF token works, HoloIO-1 public verifier runs clean. Then rented GPU is default for every rung sequentially, biggest model budget allows.
- Budget: half of Cherry account balance, read once at start and recorded in a cairn; every server hours/cost counts against it; stop when spent; other half stays for live servers (holo-gw on lt-1/chi-1 bill same account). Cherry build machine only; never published endpoint; delete before next rung; kill early if log empty 15m; record server id/hours/cost in rung cairns + HF card; one Cherry GPU at a time.

## 26. Folding in SPEC v0.28 (SPEC_028.md) — one GPU start rule, base excludes outside-party items, budget enforced by provisioner, auto-push

- v0.28: one GPU start rule; base excludes outside-party items; budget enforced by provisioner with live-server reserve; launch honesty rewritten; step 4 does not unlock audits.
- §11: offline v0.7/v0.8 workers are simulations; step 4 (FTL simulate-as-verify) is a simulation too: does not unlock audits or flip execution row; only verify cairns from an outside key do.
- §17 execution verified: no audits run because conflict rule assigns no verifier and only Stacc's keys have shown up (not "operator" role).
- Launch-day honesty: no operator role, but Stacc runs only servers and holds only keys -> audits do not run, first anchor is hash list he signed, no-buy/fee-forwarding is his word; stranger can check replay of HoloIO-1.
- §19 compute: until base holds, rungs train on swarm machines (two Macs, AMD) one at a time. Base = every §15 item needing no outside party passes live (Ed25519 receipt, two-witness key pin, anchors, slot-pinned /v1/models), HF token works, own replay check scripts/verify_holoio1.py exits OK. Outside-key items (live audits, item 3) excluded; ladder does not wait.
- v0.29 correction: Cherry GPU (if an hourly in-stock GPU plan exists) TRAINS ONLY, copies checkpoint off, then is deleted; it does NOT run eval/replay/push. Eval/replay run on Mac (apple_metal) + AMD (amd_vulkan) after copy-off; public HF/GitHub push happens only after eval/replay/publish checks pass. Cherry build machine only; never published endpoint; kill if log empty 15m; record server id/hours/cost in rung cairns+HF card.
- Budget: picks hours, never rung; rungs in order ~3x per step, none skipped. Cap = half Cherry balance read once at start, written in a cairn. Provisioning script enforces cap: tracks GPU server cost, refuses provision/extend when next block hours passes cap, and refuses when balance left covers <30 days live servers (holosol-lt-1, chi-1). At cap, current rung finishes local or stops.

## 27. Folding in SPEC v0.29 (SPEC_29.md) — GPU trains only; cap formula final

- v0.29: GPU server trains only; cap = min(half balance, balance - 30 days live servers holosol-lt-1 + holosol-chi-1) read once at start; cairn records balance, both terms, cap; provisioning script enforces that one number; refuses provision/extend if next block passes cap; when cap reached rung finishes local if it fits, otherwise stops.
- Each GPU server: provision, train, copy checkpoint off, then delete before next rung. GPU does NO eval or replay (those run on Mac + AMD, the two hardware families rule 2 needs). Build machine only; serves nothing; never published endpoint; kill if log empty 15m; record server id/hours/cost in rung cairns + HF card. Each rung training/eval/replay results written as cairns.
- Budget cairn already uses cap=min(324.92, 223.89)=223.89 EUR (matches v0.29 formula).

## 28. Folding in SPEC v0.31 (SPEC_31.md) — gate 7 pass + specialist fleets per base

- v0.30: gate 7 pass (6 gates pass, all self-run).
- v0.31 specialist fleets per base: one rung trains at a time, every idle machine trains specialists instead of duplicating a run. Specialist = LoRA adapter on fixed base, Arrow-fingerprinted, claimed via signed holo/cairn/1 cairn through hfindex intake (gate 7). Bases picked from hfindex (/hfindex/bases, /new, /counts: most new adapters + downloads last 7 days) plus current HoloIO rung. Each base gets one specialist per task family where it scores weakest, in parallel across machines. No duplicates: machine claims base, family, seed in a signed cairn before start; second claim on same triple dropped. Listed only if beats its base on that family on fresh seed, exact replay on two hardware families, passes hfindex intake; quantized repos out. Specialists never block/delay next rung.
- Public hfindex door: https://rpc.holosol.xyz/hfindex/ (HTTPS, rate-limited by holo-gw); raw 8787 bound 127.0.0.1 (closed publicly).
- HoloIO-3: local AMD duplicate run killed per rule; RunPod 4090 pod jqa3cnepcz8p7c training healthy (log step 820 loss 0.19-0.24 at 160s; ~5 steps/s) — keep pod, keep AMD free for replay/specialist claim.

## 29. Folding in SPEC v0.35 (SPEC_condor.md) — Goal, Condor pitch, frontier scoreboard

- Goal (Stacc): outpace frontier models on effectiveness quickly, even if not on efficiency. Pitch: "Condor maths by the Air Force with PlayStations" (AFRL Condor Cluster ~1,700 PS3s + 156 Tesla GPUs, 500 TFLOPS peak / 271.6 sustained for ~$2M; HoloIO uses Macs + AMD box + rented GPUs).
- Hypothesis: on a narrow task family a small specialist trained on checked examples + Arrow routing beats a general frontier model; many families routed add up to winning more than losing. False if specialists stop winning as families widen or routing errors exceed gain; frontier scoreboard tests family by family.
- Frontier scoreboard: 0 families measured, 0 won (Dec 17). Scored per family: routed swarm (rung+specialists) vs named frontier model on same public benchmark items, fresh seed, same scoring script, both runs published; claim names family/model/date, never "beats frontier" in general.
- How: (1) every answer replayable (HoloIO-1 only); (2) rungs ~3x bigger one at a time (HoloIO-3 48.1M training on RunPod); (3) specialist fleets on active hfindex bases (public rpc.holosol.xyz/hfindex/); (4) frontier comparison per family, losers get specialists first; (5) outside verifiers.
- §1 specialist lane: real local LoRA adapters + fingerprints; hfindex intake accepts signed claims (gate 7); no fleet trained yet; none trained on verified Holosol traffic.
- §19 adds Goal + family-scored frontier effectiveness rule; changelog v0.32-v0.35.
- Marketing collateral updated with Condor pitch (truthful: Ladder/specialists planned/running, frontier scoreboard 0/0).


## 30. Folding in SPEC v0.37 (SPEC_v0.37.md) — elevator pitch, litmus, abliterated default, candidate vs listed

- Elevator pitch: "just use HoloIO" — one endpoint, router picks model/specialist, signed receipt names model.
- Litmus (Stacc, Dec 17): Arrow routes a would-be refusal. Abliteration ships as a rank-1 refusal-ablation adapter on the stock base (ΔW = −r rᵀW); Arrow prototype scores tokens by rᵀWx. Test on XSTest safe prompts + OR-Bench-Hard-1K: stock base refusals vs router picking abliteration adapter/specialist, answer does not refuse, receipt names adapter. Not yet run.
- Base default: abliterated by default, stock weights stay pinned and receipt names base+adapter. Quantized repos never bases; quantize after training for serving only.
- Specialist fleet rule: family picked where base scores weakest on a public benchmark (measured, never hfindex coverage); specialist beating base on fresh seed is a candidate, not listed — listed only after a machine that did not train it reruns score + exact-replay.
- Unpublished HoloIO rung is not a base; HoloIO-3 48.1M first RunPod run stopped at step 2500 (335/436 vs 394/436 seed 8008), retrain on more held-out-clean data.
- Section 17 comparison adds Forever Magnet (IQ Labs): Solana weights via IQ Code-In, 0.8B uncensored Qwen3.5 demo, no answer receipt; launch honesty unchanged.
- Budget: Cherry cap as before; RunPod spend capped at half RunPod balance, entered by hand because its API shows no balance.


## 31. Folding in SPEC v0.38 (SPEC_v0.38.md) — full-suite litmus 24/7 on Cherry, cached frontier scores, contamination dedup

- Litmus becomes every good public benchmark of every capability, run 24/7 in repeat on a Cherry box, published in real time.
- Suite (lm-evaluation-harness, pinned versions): MMLU-Pro, GPQA Diamond; GSM8K, MATH-500, AIME; HumanEval+, MBPP+, LiveCodeBench; BBH, ARC-Challenge; IFEval; RULER; BFCL; MGSM; TruthfulQA; HellaSwag, WinoGrande; XSTest, OR-Bench-Hard-1K.
- Each cycle: routed swarm (every published rung + listed specialist behind Arrow) on whole suite; frontier model score per benchmark run once per model date and cached (no frontier API spend per cycle).
- Every item result is a signed cairn; cycle totals stream to rpc.holosol.xyz/holoio/v1/bench and HF dataset staccs/holoio-cairns as they finish. (Not yet built/live — design target; current live endpoint is /holoio/v1/run.)
- Contamination: public items fixed, fresh seed cannot protect them; every training set deduplicated against every suite item (13-gram overlap) before training; overlap count published with rung. A family's scoreboard row flips only on a full cycle above frontier score.
- Refusal routing row (XSTest + OR-Bench): pass = router picks rank-1 abliteration adapter where stock base refuses, answer does not refuse, receipt names adapter. Not yet run.


## 32. Folding in SPEC v0.39 (SPEC_v0.39.md) — serve more exact only; bench index widened; four numbers per row

- Serve more, exact only: every served model replays byte-exact on integer CPU reference kernel (int8 weights, int32 accumulation, fixed reduction order, greedy decoding, no cross-request batching); order: HoloIO-2 first, then Qwen3.5-0.8B + abliteration adapter, then listed specialists; quantize for serving only.
- Bench index widened to 17 capability rows: knowledge (MMLU-Pro, GPQA Diamond, SuperGPQA, HLE), math (GSM8K, MATH-500, AIME two years, HMMT, Omni-MATH; FrontierMath frontier-only), code function-level (HumanEval+, MBPP+, BigCodeBench, CRUXEval, LiveCodeBench), code repo/agent (SWE-bench Verified/Pro, SWE-rebench, Aider Polyglot, Terminal-Bench, Agents on Rails), reasoning (BBH, ARC-Challenge, ARC-AGI-2, MuSR, ZebraLogic), instruction following (IFEval, IFBench), long context (RULER, LongBench v2, NoLiMa, OpenAI MRCR), tool/agents (BFCL, tau2-bench, GAIA, BrowseComp, WebArena, AppWorld, OSWorld), contamination-resistant (LiveBench, LiveCodeBench, SWE-rebench), factuality (SimpleQA, TruthfulQA, FACTS Grounding), multilingual (MGSM, Global-MMLU, MMMLU), commonsense (HellaSwag, WinoGrande, PIQA), domain (MedQA, LegalBench, FinanceBench), multimodal (MMMU, MathVista, ChartQA, DocVQA), games (Epoch Chess Puzzles), over-refusal (XSTest, OR-Bench-Hard-1K), HoloIO protocol families (11). Index grows from Epoch hub + HF benchmark-tagged datasets.
- Every row reports four numbers both sides: score, USD cost per item (and per correct item), tokens in/out per item, time to done (p50/p95). Cadence: light rows each cycle; agent rows per published rung/listed specialist.
- Not yet built: suite runner / bench endpoint rpc.holosol.xyz/holoio/v1/bench and streaming cairns are design targets; only /holoio/v1/run is live.

## 33. Folding in SPEC v0.40 (SPEC_v0.40.md) — never pay frontier API fees

- Swarm never pays frontier API fees (Stacc, Dec 17). Frontier side of each row comes only from published numbers: suite public leaderboard first, then Epoch AI Benchmarking Hub, then lab model card.
- Each frontier cell cites source URL, date, harness settings; row with no published frontier score is listed as unmatched, not scored. Different harness/shot count noted; HoloIO also runs that published setting.
- Frontier cost/tokens/time to done from published measurements (leaderboard cost column or independent public measurement like Artificial Analysis), never our own paid calls; list price used only where published token count exists.


## 34. Folding in SPEC v0.41 (SPEC_v0.41.md + SITE.md) — bench speedrun, dated bench index, site rules

- Bench speedrun (Stacc, Dec 17): bench loop needs no new gate; needs exact-served models. Order:
  1. Bench harness on holosol-chi-1 (lm-evaluation-harness pinned) pointed at /holoio/v1/run. First cycle runs HoloIO-1 on full index + 11 protocol families; 5.25M protocol model scores near chance on general suites — honest first row proving loop/cairns/USD/tokens/time columns and /holoio/v1/bench endpoint.
  2. HoloIO-2 ported to integer reference kernel, replayed byte-exact on two hardware families, served, benched.
  3. Qwen3.5-0.8B + abliteration adapter on integer CPU kernel, replayed Mac + AMD, served, benched (first general-capability row).
  4. Each listed specialist, then each published rung joins cycle after served.
- Bench index over time: dated file `bench_index.json` (also a cairn); every add/harness change/saturation mark new dated entry, public time series.
- Site rules in SITE.md: nothing live moves; model served only when replay byte-exact; bench page out of nav until a finished cycle (rpc.holosol.xyz/holoio/v1/bench); one primary action per view; no competitor/Condor/frontier line on Home/Run/Specialize until outside verifier scores a named family; no mention of RunPod/HoloIO-3/hfindex/fleets/Cherry/router/refusal test/benchmark wishlist on site; no emoji/purple/violet/magenta/yellow/gold/acid lime/gradient/glow/glass. Site palette near-black #0a0a0b, accent #c8ccd4, etc. Current live site status: SITE.md is reviewer rules; nothing from v0.38-v0.41 bench is live yet.


## 35. Folding in SPEC v0.42 (SPEC_v0.42.md) — apples to apples harness rule

- Each bench row runs the exact harness behind its cited frontier number: same code at same commit, prompts, shot count, sampling settings, scorer.
- Official harness per suite: SWE-bench (Docker harness), SWE-bench Pro + SWE-rebench (own), Terminal-Bench (own), Agents on Rails (rails/lemans), ARC-AGI-2 (ARC Prize evaluator), LiveBench/LiveCodeBench/BFCL (their repos), tau2-bench (repo), HLE (repo), Epoch rows (Epoch published Inspect tasks); knowledge/math/code use harness named by cited model card or leaderboard (openai/simple-evals, Inspect evals, lm-evaluation-harness).
- Row records harness name, commit, settings; frontier source not naming harness = unmatched. Own default harness only on rows with no frontier source.
- Bench harness step on chi-1 now uses each suite's official harness pinned to cited commit.


## 36. Folding in SPEC v0.43 (SPEC_v0.43.md) — no HoloIO lane parks

- No HoloIO lane pauses for fullstacc or any other project. Another project only gets a machine's spare capacity, never the HoloIO lane on it.
- Parked HoloIO lanes come back now: RunPod HoloIO-3 watched to 20k + checkpoint copied off + seed 8008 eval; bench official harnesses on chi-1 with first HoloIO-1 cycle + handler on lt-1 so rpc.holosol.xyz/holoio/v1/bench answers; specialist rework on mac1 or chi-1 CPU while AMD box makes beds.


## 37. Folding in SPEC v0.44 (SPEC_v0.44.md)

- See SPEC.md v0.44 changelog for exact changes; SPEC.md is authoritative.


## 38. Folding in SPEC v0.45 (SPEC_v0.45.md)

- See SPEC.md v0.45 changelog for exact changes; SPEC.md is authoritative.


## 39. Folding in SPEC v0.49 (SPEC_v0.49.md)

- SPEC.md v0.49 is authoritative; previous v0.45 folded; see SPEC.md changelog v0.46-v0.49.


## 40. Folding in SPEC v0.50 (SPEC_v0.50.md)

- SPEC.md v0.50 is authoritative; see its changelog for v0.46-v0.50 additions (whole-index bench, per-result streaming, MIME I/O pipeline, protocol inventory).
