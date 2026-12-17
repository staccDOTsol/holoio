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
