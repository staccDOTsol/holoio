# HoloIO Swarm: SPEC

Status: draft v0.53, 2026-12-17. Changelog at the end. Paper results are as their authors report; swarm results are as the swarm reports; neither independently checked here unless marked verified.

## Goal
Outpace frontier models on effectiveness quickly, even if not on efficiency (Stacc). The pitch: Condor maths by the Air Force with PlayStations. In 2010 the Air Force Research Lab built the Condor Cluster from about 1,700 PlayStation 3s plus 156 Nvidia Tesla GPUs: 500 TFLOPS peak for about $2M (AFRL's own slides: 1,716 PS3s, 271.6 TFLOPS sustained; Air Force press said 1,760). At the time the No. 1 system, Tianhe-1A, ran 2,566 TFLOPS on Linpack. HoloIO makes the same bet with Macs, an AMD box and rented GPUs, and has not proven it yet (scoreboard below): a ladder of base models (19) plus fleets of small specialists per base (19), routed by Arrow (2), each answer tied to a model by a signed receipt (1, 15), anchored on Solana (12).

Elevator pitch: Privacy first. Abliterated first. No operator. No account. No tracking scripts. Models are abliterated by default and routed through one endpoint, including for a prompt the stock base would refuse, and every answer carries a signed receipt naming the model that gave it. Same site hosted on Tor: ngdvblcxyxatwwm453lijliu6kt5lekfieoil6qx6a45kakoncshczid.onion. Qubes + Omarchy as HoloIO userland (section 21): compartmented userland where no human in the loop is ever required; every option stays open, with no operator; nobody has to work out what to run or who to pay.

Hypothesis: on a narrow task family, a small specialist trained on checked examples and picked by a router beats a general frontier model, because the frontier model spreads its capacity over everything and the specialist spends all of its on one family. Many such families, routed, add up to a system that wins more families than it loses without matching frontier compute. It is false if specialists stop winning as families widen, or if routing errors cost more than the specialists gain; the frontier scoreboard tests it, family by family.

Scored one task family at a time: the routed swarm against a named frontier model on the same public benchmark items, fresh seed, same scoring script, both runs published. Frontier scoreboard (Dec 17): 0 families measured, 0 won. First targets are the families where specialists are cheapest to train and exact to check. Site rule: no "beats frontier" unless the line names the family, the model and the date.

Litmus (Stacc, Dec 17): every good public benchmark of every capability, run 24/7 in repeat on a Cherry box, published in real time. Every row reports four numbers for both sides: score, cost (USD equivalent per item and per correct item), tokens (in and out per item) and time to done (wall clock from request to final answer, p50 and p95). Effectiveness decides the scoreboard; cost, tokens and time to done are published beside it, never hidden.

Bench index (rows; a suite is added when it has public items, a public scorer and a published frontier score):

| Capability | Suites |
|---|---|
| Knowledge | MMLU-Pro, GPQA Diamond, SuperGPQA, Humanity's Last Exam (HLE) |
| Math | GSM8K, MATH-500, AIME (latest two years), HMMT, Omni-MATH; FrontierMath (Epoch, held privately: frontier scores only, entered when Epoch scores a HoloIO model) |
| Code, function level | HumanEval+, MBPP+, BigCodeBench, CRUXEval, LiveCodeBench |
| Code, repo and agent | SWE-bench Verified, SWE-bench Pro, SWE-rebench, Aider Polyglot, Terminal-Bench, Agents on Rails (Rails' LLM benchmark, github.com/rails/lemans) |
| Reasoning | BBH, ARC-Challenge, ARC-AGI-2, MuSR, ZebraLogic |
| Instruction following | IFEval, IFBench |
| Long context | RULER, LongBench v2, NoLiMa, OpenAI MRCR |
| Tool use and agents | BFCL, tau2-bench, GAIA, BrowseComp, WebArena, AppWorld, OSWorld |
| Contamination-resistant (refreshed) | LiveBench, LiveCodeBench, SWE-rebench |
| Factuality | SimpleQA, TruthfulQA, FACTS Grounding |
| Multilingual | MGSM, Global-MMLU, MMMLU |
| Commonsense | HellaSwag, WinoGrande, PIQA |
| Domain | MedQA, LegalBench, FinanceBench |
| Multimodal (rows open once a rung takes images) | MMMU, MathVista, ChartQA, DocVQA |
| Games | Epoch Chess Puzzles |
| Over-refusal | XSTest, OR-Bench-Hard-1K |
| HoloIO's own | the 11 protocol families of HoloIO-1/2 (ack, bt_ext, bt_hs, bt_msg, ctx, dns_q, echo, frame, http_req, http_resp, tracker) |

The index grows: each cycle checks the Epoch AI Benchmarking Hub and HF datasets tagged as benchmarks for new suites, and a suite that meets the rule above is added as a row with its date. Saturated suites stay listed but are marked; they are never the only evidence for a family win.

Cadence: function-level, knowledge, math, reasoning, factuality, multilingual and commonsense rows run every cycle; repo and agent rows (SWE-bench, Terminal-Bench, Agents on Rails, OSWorld, WebArena, BrowseComp) run once per published rung or listed specialist, because each item is a full sandboxed session.

Cost rules: HoloIO cost per item = (GPU or CPU hours used × the box's hourly price, Cherry or RunPod as billed) ÷ items, plus any x402 price charged, all in USD; payments in SOL or HOLOIO are converted at the price at the receipt's slot. Frontier cost per item, tokens and time to done come from published measurements (the leaderboard's own cost column where it has one, else independent public measurement such as Artificial Analysis), never from calls we pay for; list price is used only where a published token count exists. Tokens are counted with each side's own tokenizer and reported as such. Time to done includes queueing and routing, not only generation.

Each cycle runs the routed swarm (every published rung and listed specialist behind Arrow); the swarm never pays frontier API fees (Stacc, Dec 17). The frontier side of each row comes only from published numbers: the suite's own public leaderboard first (SWE-bench, ARC Prize, LiveBench, LiveCodeBench, HLE, Terminal-Bench, BFCL, tau2-bench), then Epoch AI's Benchmarking Hub, then the lab's model card. Each frontier cell cites its source URL, date and harness settings; a row with no published frontier score is listed as unmatched, not scored. Apples to apples (Stacc, Dec 17): each row runs the exact harness behind its cited frontier number: same code at the same commit, prompts, shot count, sampling settings and scorer. Official harness per suite: SWE-bench (its Docker harness), SWE-bench Pro and SWE-rebench (their own), Terminal-Bench (its harness), Agents on Rails (rails/lemans), ARC-AGI-2 (ARC Prize's evaluator), LiveBench, LiveCodeBench and BFCL (their repos), tau2-bench (its repo), HLE (its repo), Epoch rows (Epoch's published Inspect tasks); knowledge, math and code rows use whichever harness the cited model card or leaderboard names (openai/simple-evals, Inspect evals or lm-evaluation-harness). The row records harness name, commit and settings; a row whose frontier source does not name its harness is marked unmatched. Our own default harness runs only on rows with no frontier source. Every item result is a signed cairn (12) and each cycle's totals stream to a public endpoint (rpc.holosol.xyz/holoio/v1/bench) and the HF dataset staccs/holoio-cairns as they finish. Contamination: public items are fixed, so a fresh seed cannot protect them; every training set is deduplicated against every suite item (13-gram overlap) before training and the overlap count is published with the rung. A family's scoreboard row flips only on a full cycle above the frontier score.

Measurement rules (v0.45, from the first cycle 20261217T031244Z): time to done is end to end, measured at the caller over the public URL, never model compute alone (the first cycle's 0.23 ms p50 was compute). USD per item always includes the harness and serving boxes' machine hours at their Cherry or RunPod price, so it is never 0.0. Rungs are compared only on the same fresh seed in the same cycle, with the 13-gram overlap count beside each score; a smaller rung beating a larger one on different seeds (HoloIO-1 396/436 on 8501 vs HoloIO-2 394/436 on 8008) is not a result.

Refusal routing (one row of the suite): abliteration is a rank-1 weight edit (ΔW = −r rᵀW, r the refusal direction), so it ships as a rank-1 adapter on the stock base, and its Arrow prototype (Wᵀr) scores each token by rᵀWx, its projection on the refusal direction. On XSTest and OR-Bench, pass = the router picks that adapter where the stock base refuses, the answer does not refuse, and the receipt names the adapter. Not yet run.

How it gets there, in order: (1) every answer replayable (done for HoloIO-1 only); (2) rungs about 3× bigger each, one at a time (HoloIO-3, 48.1M: first RunPod run stopped at step 2500, 335/436 against HoloIO-2's 394/436 on seed 8008, memorizing; retrain on more held-out-clean data); (3) specialist fleets on the bases hfindex shows are most active (public at rpc.holosol.xyz/hfindex/); (4) frontier comparison per family, losers get specialists first; (5) outside verifiers, so a win is checked by someone other than the swarm.

## 0. Core rule
Every call yields one receipt with three separate fields:
- **payment**: what someone wanted (demand signal). Never a truth label, never router trust.
- **verification**: an independent check of the result (schema checker, reference replay, exact circuit). The only thing that feeds training and trust.
- **slot**: the finalized Solana slot that fixes which expert manifest was eligible.

Prompts and transcripts stay off-chain and out of shared training by default. Only public or explicitly opted-in, verified examples train shared experts.

## 1. Lanes (status as the swarm reports it, 2026-12-17)
| Lane | What | Status |
|---|---|---|
| Compiled | exact I/O as fixed circuits | `staccs/HoloIO-1` @819b6c0 (exact codec ≤64 B; stress 320/320 mac1, AMD Vulkan 600/600, mac2 319/320 first pass, one UDP timeout whose retry matched, so exact on every returned output). `staccs/HoloIO-2` polish2 (model sha a25e76de…), not exact: 394/436 = 90.37% on fresh held-out seed 7007 (the headline; the original seed 3003 set scores 391/436 = 89.68%, weak families ctx and dns_q unchanged) |
| Specialist | adapters on a fixed base, fleets per base (19) | real MLX LoRA adapters + fingerprints built locally (w17); hfindex intake accepts signed claims (gate 7); no fleet trained yet; none trained on verified Holosol traffic |
| Personal | per-user adapters, private | not built |
| Router | Arrow + GenKnowSub | local implementation (w3, 29 tests); WAN router 2.1 to 2.8 in progress (w27); 2.9 not built |

One endpoint gives a checkable answer: HoloIO-1 at rpc.holosol.xyz/holoio/v1/run returns an Ed25519 hr1 receipt (model, input, output and body hashes, finalized slot) under a key pinned by Solana memo 4PQxcE…; a stranger can rerun HoloIO-1 and compare; error calls get no receipt. rpc.holosol.xyz/v1/models lists holoio-1 as listed, canonical false, slot-pinned to a signed hash list (memo 2XQFMZ7b…). Every other X-Holo-Receipt header (aichat.fyi, other holo-gw paths) is still a stub or an HMAC receipt that only its signer can check; treat it as no receipt. Nothing yet learns from Holosol traffic.

## 2. Router (Arrow over the open internet)

Base method:
- Arrow (arXiv 2405.11157): per-layer prototype per adapter = top right singular vector of B·A; tokens scored |x·v|, top-k, softmax. No trained router: an expert is routable the moment its prototypes load.
- GenKnowSub (ACL 2025 short 54): subtract a **trained general adapter** update before computing prototypes.
- Unverified experts are gated out entirely. Trust weighting (score × trust) is our extension; benchmark separately, after gating.
- Batched apply (S-LoRA / Punica grouped matmul).

```python
def fingerprint(A, B):
    Qa, Ra = torch.linalg.qr(A.T); Qb, Rb = torch.linalg.qr(B)
    U, S, Vh = torch.linalg.svd(Rb @ Ra.T)
    return Qa @ Vh[0]
```

Plain Arrow assumes one box, a fixed adapter set and deterministic math. Internet deployment breaks all three. Revisions:

### 2.1 Lag: two-level routing
A WAN round trip (20 to 200 ms) exceeds a decode step (10 to 30 ms), so per-token routing never crosses the network.
- **Global hop (per request or per chunk of C tokens), computed by the client SDK (2.9). This is not Arrow:** mean-pool layer-0 (embedding) vectors of the prompt prefix, O(P·d), no model run. Score against family centroids, O(√E·d), then against one pooled prototype per expert in the chosen families. Aggregate per node over the experts it holds; pick the node with the best coverage-weighted score minus λ·RTT. Centroids and pooled prototypes are published in manifest(slot), so the hop is a pure function anyone can recompute.
- **Local hop (per token, per layer):** Arrow over the experts the global hop selected that are resident on that node. Full per-layer prototypes live only on nodes.
- **Migration:** if the chunk router prefers another node by more than margin μ, hand off at the chunk boundary. Same base, so the cost is one re-prefill of the context on the new node, not a KV transfer.
- **Pool hop:** unchanged; a first hop picks the base-model pool, then the above runs inside it.

### 2.2 Manifest lag: slot-pinned routing
Nodes see different manifest slots. A routing decision is a pure function route(slot, prompt, prototypes(manifest(slot))). Requests name the slot; a node accepts slots within the last R anchor windows and refuses older ones. In-flight requests finish on their starting slot (section 3 stage 7).

### 2.3 Numeric entropy: replayable routing
GPU float drift flips near-ties between nodes, so verification would fail on noise.
- Scores in fixed point (int16 cosine after L2 normalize).
- Ties broken by expert hash.
- Hysteresis: switch expert only when the challenger beats the incumbent by ε.
- Routing is fully determined by (slot, prompt, seed, manifest). The trace is a commitment to that result, not a second source of truth: per-token, per-layer picks are encoded as deterministic CBOR leaves (2.9.11) and the receipt carries only their Merkle root. Auditors recompute the route and open sampled leaves; a leaf that disagrees with the recomputed route is the fraud.

### 2.4 Sampling entropy
Sampling seed = H(slot_hash ‖ request_id). Any output is reproducible from its receipt.

### 2.5 Churn: availability-aware routing
- Mask experts with no live replica (availability attestation, section 13).
- Hedge to a second replica after timeout τ; top-k falls through to the next expert.
- Prototypes belong to the expert hash, not the node; any replica serves.

### 2.6 Adversarial entropy
- **Prototype hijack:** an adapter shaped so its prototype aligns with common token directions wins most routing. Countered by prototype normalization, GenKnowSub, and a per-expert routing-share cap s_max per anchor window.
- **Prompt steering to a colluding expert:** countered by the trust gate plus an independent verify (section 12); steering earns nothing without verified results.
- **Score inflation by the serving node:** the trace hash makes routing checkable; a node whose trace doesn't match route(slot, prompt) fails spot checks (section 6).

### 2.7 Retrain drift
Prototypes are keyed by expert hash. A retrain is a new hash, so stale prototypes can never route to new weights.

### 2.8 Scale
Arrow is untested past a few hundred adapters per pool. Beyond that, cluster prototypes into families and route coarse-to-fine inside the global level.

Open parameters: C=64 tokens, λ tuned so 100 ms RTT costs one score decile, μ=ε=0.02 (int16 units scaled), R=5 windows, τ=2× p50 latency, s_max=25%.

### 2.9 Decentralized, bribe-resistant routing
The router is a pure function, so there is no router operator and nothing to vote on. The attack is a serving node steering traffic to an expert whose owner pays it a kickback. Defense is an optimistic fraud proof, not a per-call proof.
1. **Client-side global hop:** prototypes are public in manifest(slot). The client SDK computes the global hop (pool, node, expert set) and signs it into the request. The node has no discretion over which experts are eligible.
2. **Commit before audit:** every receipt carries the trace Merkle root (2.3). Receipts are batched into the next cairn merkle root (section 13), so the node is committed before any audit is drawn.
3. **Random prover, chosen after the fact:** a VRF over a later finalized slot hash selects which receipts get audited (rate p_audit per domain) and which staked verifier replays each. Neither is known at serve time, so nobody can be bribed in advance. A verifier is never assigned receipts from its own owner.
4. **Slash sized to the bribe:** node stake ≥ max_kickback_per_call ÷ p_audit, with margin. A failed replay slashes the node and drops its trust; a verifier proven to cover a mismatch (retract upheld by k others) is slashed too.
5. **Open challenge, paid:** any key can replay any anchored receipt within W slots and post a retract with the opened mismatching leaf. The first upheld challenger takes a bounty share β of the slash (default 50%); the rest burns. Random audits bound average cheating; paid challenges catch targeted bribes that random audits would miss for thousands of calls (13).
6. **Why not ZK:** proving per-token Arrow plus adapter application in a SNARK is too heavy today. Replayable fixed-point traces (2.3) plus random audits give the same no-bribe property cheaply. Revisit when proving cost per token falls below serving cost.

7. **Beacon:** audit selection uses seed = H(finalized slot hash at anchor_slot + D) where D = 32 slots after the anchor that commits the receipt batch, combined with a VRF from a staked committee (threshold t of n; any t reveal suffices). Slot hash alone is grindable by the leader only by skipping its own slot, which costs it the block; the committee VRF removes that residual bias. If the committee stalls past 2D, fall back to slot hash alone and double p_audit for that window.
8. **Stake sizing:** kickback is not observable, so size against a cap. Per domain: fee_ref = median per-call fee over the last 7 days of anchored receipts; kickback_cap = κ·fee_ref (κ default 50, raised per domain by rule-fork when disputes show bigger bribes). Node stake ≥ kickback_cap ÷ p_audit × 2 per concurrent request slot, denominated in HOLOIO and valued at the 7-day TWAP of the on-chain HOLOIO/USDC pool (no external oracle; same price feed as 18.4). Low-fee, high-bribe domains therefore need a higher κ or higher p_audit; f refuses to list a domain without both set.
9. **Lockup:** stake withdrawal cooldown ≥ W + 2D + one full anchor window, so a node can't exit before its last receipts are auditable.
10. **Inclusion and withholding:** a receipt is valid only if its hash appears in an anchored cairn batch within one anchor window of serving. The client keeps the signed receipt and can post it directly as a cairn; a signed receipt the node never anchored is proof of withholding and slashes the node like a failed replay. Payment settles against the anchored receipt, so a node that withholds also forfeits the fee.
11. **Canonical trace encoding:** trace = CBOR, deterministic (RFC 8949 §4.2), fields in order {f_version, slot, request_id, pool, node_set, chunks:[{chunk_idx, layers:[{layer, experts:[hash], weights:[int16]}]}]}; trace_hash = sha256(trace). Scores and weights computed on the pinned reference kernel set (section 13) for replay; a replay mismatch counts only if it reproduces on the reference kernel.
12. **Verifier conflict graph, recomputable:** edges come only from data f can recompute: a declared owner in the key's registration cairn; co-signers on the same cairn; and the Solana funding source of each stake account (the account that transferred the stake, read on-chain at the anchor slot). Behavioural edges (how often two keys verify each other) are excluded, because assignment is random and honest verifiers would be linked by chance. Sampling is stake-weighted over keys at graph distance ≥ 2 from the node and from the expert owner. Covering a mismatch slashes the verifier (4).
13. **Audit confidence** (random audits alone; paid challenges in 5 shorten it): a node cheating on fraction c of calls at audit rate p is caught with probability 1 − (1 − c·p)^N after N calls. At c = 5%, p = 1%: about 39% after 1,000 calls, 99% after about 9,200. Section 10 item 8 must report the catch-time distribution over at least 100 seeds, not one run, and run an honest node through disputes and tolerance-band noise with zero slashes.

Open parameters: p_audit 1% default, 10% for high-value domains; κ = 50; D = 32 slots; committee t/n = 3/5.

## 3. Ingestion (must be easy)
One artifact in, one gated expert out. Three doors, one backend.

Inputs: jsonl {prompt, completion} | verified Holosol capture slice (opt-in, signed) | LoRA on a pool base | full fine-tune (diff + low-rank fit). Rejected: quants, base_hash mismatch.

Stages:
1. `validate`: schema, base_hash, dedupe, PII strip, opt-in flag.
2. `verify`: drop any example without a passing verification field. Paid-but-wrong never passes.
3. `train`: weighted SFT on checked examples. LoRA by default; HERA (2612.10249) only as an A/B arm.
4. `eval`: held-out later slots + pool canaries; drift < 2% on existing experts.
5. `fingerprint`: GenKnowSub + Arrow prototypes.
6. `manifest`: signed {adapter_hash, base_hash, parent, owner, domain, eval_report}; promoted at a finalized slot.
7. `serve`: in-flight requests finish on the manifest they started on.

Doors:
- **CLI**: `holo expert add ./data.jsonl --base <hash> --domain solana-idl` ; `holo expert status|pull <id>`
- **SDK** (TS, Python): same verbs, job handle with stage events.
- **Web + WebGPU**: drop a file, train small bases in the browser with forward-only zeroth-order updates (GaNsZO 2612.07143, up to 43% less memory than HiZOO). Bigger bases go to a paid node job. User signs the manifest with their wallet. Browser training speed is unmeasured.

## 4. Personal lane
Same pipeline, private domain `user:<pubkey>`. Memory per user can follow SpillKV (2612.24831): bounds GPU cache only, not host storage or re-read time, and loses on some whole-context tasks. Unsloth GGUF training is a separate offload path; not shown to stack with GaNsZO on 8GB.

## 5. Compiled skills
Write exact skills into gated heads (2611.28483: 82 modules took Qwen2.5-1.5B BBH 20 to 83, with prompt-level routing; only some circuits had exactness proofs). HoloIO-1 is the first such artifact. Count a module as exact only with a proof or exhaustive check.

## 6. Payment, trust, fitness
- x402 via PayAI; split by routed weight; royalties up lineage.
- Trust = EMA of **verified-correct** results, not dollars.
- Spot checks: VRF-selected sample replayed by a VRF-assigned staked verifier (2.9); deterministic mismatch (output or router trace) slashes stake.
- No verified calls for N epochs: weight decays to 0. Nothing deleted.
- Fitness and selection: section 14.

## 7. Proof the node runs the canonical weights
Matching outputs alone is weak proof (a different model or a stacked LoRA can imitate outputs). Stronger: challenge prompts derived from the finalized slot hash, temp 0, node returns a hash of top-k logits at fixed layers; reference node checks. Needs exact weights and kernels to match. Does not stop a node that relays to an honest node; pair with latency bounds or TEE attestation.

## 8. Anti-collapse
- Verified means verified by a verifier f assigned (not the worker's owner, graph distance ≥ 2). Until f can assign one, nothing retrains and no trust moves; operator-signed checks are logged but never count.
Closed LLM loops converge in meaning (Kong et al., Nat. Mach. Intell. 2026). Train on outside evidence only; track per-pool semantic diversity against held-out external sets. Market traffic is not assumed to fix it.

## 9. Not claims
- Cross-base transfer (2612.15723) moves fact activations, 16 to 25% recall, not LoRA weights. Research only.
- The hallucination theorem does not make the swarm an oracle.
- Lim-PO's SFT reduction holds for constrained recommenders with enumerable rewarded outputs, not arbitrary paid calls.

## 10. First test (before any new chain, personal training or live remote hops)
1. One read-only Holosol lane, one exact schema checker, two same-base adapters.
2. Replay permissioned, verified examples in slot order.
3. Compare base vs Arrow vs Arrow+GenKnowSub on later held-out slots.
4. Inject one paid-but-wrong receipt; prove it never enters training or raises trust.
5. Promote one signed manifest at a mock finalized slot; show an in-flight request stays on the old manifest.
6. Routing disagreement rate: two clients and two nodes on the same slot run the global hop (2.1, pooled layer-0) and the local Arrow hop on the same 1,000 requests; target 0 mismatches in either hop and in trace roots.
7. Throughput and score at 10, 100, 1,000 experts: client global-hop latency and centroid download size; per-token vs per-chunk; rank-1 Arrow vs GenKnowSub for the local hop.
8. Bribed node: one node routes 5% of traffic to a favored expert off-trace; VRF audits at p_audit catch it within the expected count and slash it; an honest node is never slashed.

## 11. Build order
Built locally (swarm reports): receipt schema, CLI, TS and Python SDKs, web demo, Arrow router, cairns, consensus f, anchor clock, spot checks, payment splits, anti-collapse gate. Gated live order (REBUILD): 1 replayable receipt (pass: HoloIO-1 Ed25519 endpoint only), 2 cairns on any transport (pass: holo-gw plus HF dataset, two anchorers, same manifest), 3 anchor (pass), 4 FTL simulate-as-verify (pass), 5 slot-pinned /v1/models against a signed hash list (pass; not a canonical manifest, 13), 6 dropped, 7 hfindex intake (pass: two local LoRA adapters accepted with signed claim cairns, a quantized GGUF and a base-hash mismatch rejected; nothing activated or verified). Every pass is self-run: no outside verifier has checked any of it.
Offline v0.7/v0.8 workers (WAN router, fitness, section 10 items 6 to 8) are simulations; they do not count as gates. Step 4 (FTL simulate-as-verify) passing is a simulation too: it does not unlock audits or flip the execution row; only verify cairns from an outside key do.

## 12. Coordination: cairns on any transport

Agents (experts, trainers, verifiers, Skydive lanes) coordinate by leaving cairns: small signed markers, the way trail markers tell the next walker where to go. No central queue; any agent reads the trail and acts.

One chain, one consensus. Solana is the only chain and Solana finality the only consensus (13). There is no second chain, no graph of our own, no mining. A cairn is signed JSON posted on any transport an agent knows how to talk or chooses to talk: holo-gw, an HTTP endpoint, a peer's socket, IPFS, a file in R2 or HF. Transport carries cairns; it decides nothing. Only cairns under a finalized Solana anchor exist for f.

Cairn = one JSON object, canonical encoding (sorted keys, no whitespace), schema holo/cairn/1, signed ed25519 by the posting key:
- kind: claim | result | verify | handoff | retract
- task: content hash of the task spec (the thread root)
- prev: hash of the cairn this one answers (claim answers task, result answers claim, verify answers result)
- slot: finalized Solana slot it was written against (ties it to a manifest version, section 3)
- body: sha256 of the payload; the payload itself stays off-chain at a content address (R2 or HF), per section 0
- lease (claim only): slots until the claim lapses; others skip a task with a live claim
- score (result/verify only): eval number and eval-set hash
- key, sig: posting public key and signature over the rest
- max 2000 bytes

Anchoring: once per window, anyone (an anchorer) gathers the cairns they have seen, builds a Merkle root over their hashes in sorted order, and writes the root into a Solana memo, publishing the leaf list at a content address. Anchoring is permissionless and plural: several anchorers may cover the same window; f takes the union of all leaves under any finalized anchor for that window, deduplicated by hash. A cairn nobody anchored does not exist; its author can anchor it themselves for one memo fee. Censorship by one transport or one anchorer costs at most one window.

Flow: someone posts a task. A free agent posts claim with a lease. It works, uploads the payload, posts result. A verifier that f assigned (2.9, 8), never the worker's key or owner, reruns the eval and posts verify. Only verify cairns move trust and feed training (section 6); a result with no verify counts for nothing. A wrong verify that someone else disproves gets a retract and a stake slash.

Spam and Sybil: transports set their own rate limits; f ignores unsigned or malformed cairns. Sybil resistance is HOLOIO stake only (2.9.8, 18): an unstaked key can post claims and results, but its results count only after a staked, assigned verifier; slash on retract. No proof-of-work, no mining.

Specialists. Choices that matter but are not consensus are specialist roles, routed and paid like any expert (2, 14), never hard-coded:
- **Transport specialist:** picks which transports an agent talks (latency, censorship, cost, reach) and which anchorers to post to. Scored on its cairns' anchor rate and time-to-anchor. Any agent can run its own; none is canonical.
- **Leanify specialist (Lean 4):** domains whose results are Lean proofs verify by the kernel, not by a judge: a verify cairn is "the proof checks under kernel hash h". Strongest verify the swarm has; same assignment rules (2.9, 8). Leanify-1 (459 proofs, staccs/Leanify-1-Kernel) is the seed.
- **Nash specialist:** checks a mechanism change (a new f version, a parameter in 2.9, 14 or 18) for profitable deviations: proposes a deviation strategy and its payoff under the stated parameters, or a Lean proof that none beats honest play within the model. A change to f ships only with a Nash cairn verified by an assigned verifier; a found profitable deviation blocks it.
Specialists compete on fitness (14) like everything else; their outputs are cairns, so f treats them the same.

First test add-on: run section 10 with every step written as cairns, two staked keys (worker, verifier), posted over holo-gw and one second transport, anchored by two independent anchorers; f must give the same manifest from either anchorer's leaf list plus the union. This replaces the old gate 2 run on the qwencoin graph, which must re-run.

## 13. Consensus while everyone forks

Rule: nobody needs to agree on weights. Forking, retraining and running private copies is free and expected. Consensus covers one small object: the manifest, the list of canonical experts with their hashes, lineage, trust and router fingerprints, at a given slot.

Manifest is a pure function. manifest(S) = f(manifest(S-1), all cairns covered by a finalized anchor at or before slot S). f is open-source and versioned. Anyone with the cairns recomputes the same manifest, so agreement comes from determinism, not voting.

Ordering is borrowed, not built. Cairns travel on any transport (12). Once per window anchorers write Merkle roots of the cairns they saw into Solana memos. f reads only cairns under a finalized Solana anchor, so Solana finality fixes order and cutoff. A cairn that misses the window lands in the next one.

What makes an expert canonical:
- a result cairn, then verify cairns from at least k distinct staked keys (not the worker's), median score over the bar for its domain
- a challenge window of W slots with no upheld retract
- availability: at least m nodes attest they hold the weights and answer the section 7 challenge for that hash
- it doesn't hurt the general set (section 8 anti-collapse eval) beyond tolerance

Forks, by kind:
- **New adapter or retrain:** a new hash with a parent pointer. It goes through the same path; if it beats the parent on the parent's eval, routing shifts to it and the parent stays listed. Lineage is kept forever.
- **New base model:** a new pool with its own manifest branch. Pools never mix weights (section 9); the two-hop router picks the pool first.
- **Private fork:** never enters the manifest. Fine; it just earns no routing or trust.
- **Rule fork (new f):** a new f version activates at a named slot. Nodes that don't upgrade compute the old manifest, like any client split. Receipts carry the f version and slot, so users and routers see which side served them. Rule changes are social; content changes are mechanical.

Nondeterminism: GPU evals drift in the last digits. Verifiers report scores with the eval-set hash and a tolerance band, and f takes the median of k. The section 7 logit-hash challenge runs on a pinned reference kernel set (or CPU) so hashes match exactly.

Disputes: anyone can rerun a verified result inside W and post retract with their own score and payload. If k other staked verifiers side with the retract, the bad verifiers' stake is slashed and the expert drops out at the next manifest. After W the result is final unless f changes.

Serving honestly: every request and receipt names the manifest slot and f version. A node serving weights that don't match manifest(slot) fails the section 7 challenge and loses trust. A user can always pin an older slot.

Open parameters for the first test: k=2, W=150 slots, m=2, anchor window 1 min (about 150 slots).

## 14. Fitness: permissionless market selection

The swarm runs as anarcho-capitalist Darwinism: no admin decides which experts live. Anyone can enter, fork, price and exit; selection is mechanical. Market forces only work as fitness if demand and truth stay separate (section 0), so fitness has two factors.

fitness(e, window) = verified_quality(e) × demand_share(e)
- **verified_quality:** trust EMA from verify cairns (section 6). The truth filter. Zero means unroutable, whatever it earns.
- **demand_share:** share of paid routed weight in the window. The allocation signal. It says what to work on, never what is correct.

Darwinian mapping:
| Biology | Swarm |
|---|---|
| organism | expert hash |
| reproduction | fork or retrain with parent pointer |
| inheritance | lineage royalties up the tree |
| mutation | retrain, new data, new adapter rank |
| selection | routing share at the next manifest |
| death | decay to weight 0 after N epochs without verified calls; stays listed, revivable |
| niche | domain bucket and pool |

Failure modes of pure markets, and the mechanical fix for each (no admin discretion):
- **Rich get richer:** routing share compounds and starves newcomers. Exploration budget: a fixed fraction ρ of routed weight goes UCB-style to gated experts with few verified calls; plus s_max (2.6).
- **Parasite forks:** copy the parent, change noise, collect routing. A fork displaces its parent only by beating it on the parent's eval by margin δ; otherwise it shares the niche and royalties flow up.
- **Goodhart on the verifier:** experts fit the eval, not the task. Eval sets rotate from held-out later slots and Old Faithful frozen history; verifier stake is slashed on upheld retracts.
- **Collusion rings** (worker and verifier keys under one owner): k distinct staked verifiers, verifier assignment seeded from the slot hash, slash on disproof.
- **Sybil:** HOLOIO stake only (12, 18); no proof-of-work or mining.
- **Monoculture:** section 8 diversity metric is a manifest condition, so a niche of near-identical experts loses canonical status.
- **Commons erosion of the shared base and general eval:** canonical status requires no regression on the general set (section 13).

Governance is exit, not voice: a rule change is a new f version that nodes adopt or ignore (section 13). Users pin the slot and f version they trust.

What this does not claim: that market selection converges to truth by itself. It converges to what verifiers can check and buyers want. Domains with no mechanical verifier stay out of the shared lane.

First test add-on: run section 10 with ρ=10%, δ=1 eval point, and one deliberate parasite fork; show it gains no routing share over its parent.

## 15. Deployment checklist (live)
Before any step counts as live:
1. The HoloIO-1 endpoint on holo-gw (one named URL, published in the launch post) returns a signed X-Holo-Receipt on a real request that a stranger can replay. Fields: unrouted exact-codec call = model hash, slot, input hash, output hash, signature, replayed on the reference kernel; routed call (after 2.9 ships) adds manifest, f version, seed and trace root. A header alone does not pass. The signing key is the node's own key, published in its registration cairn and pinned by a Solana memo signed by that key; the verifier reads it from that memo through two witnesses (item 6), never from the signing box or a hardcoded copy alone. aichat.fyi serves a non-HoloIO model and is out of scope for this item; probe recorded in results/rebuild_gates.json. Gate 5 depends on this.
2. Receipts appear in an anchored cairn batch within one window.
3. Spot-check audits fire at the configured p_audit on live receipts.
4. Offline simulations (WAN router, fitness, bribe sim, conformance matrices) never count toward this list.
5. HF cards and the GitHub repo are pushed after every gate change, so the public record matches the gate file.
6. **No operator side.** Every role (gateway, anchorer, cairn relay, vault crank, verifier, auditor) is permissionless; anyone runs it, and f treats a role run by Stacc the same as one run by a stranger. Each node picks its own Solana RPC; holosol is the SDK default because it is the product, not because anything depends on it. A check counts only with two RPC witnesses that are not both run by the party being checked; slot, block time, finality and memo contents must agree, or the check fails. Day one only Stacc's keys run these roles: that is a fact about who showed up, not a role in the design.

## 16. Complexity (big-O) pass

Symbols: E experts in a pool manifest, L layers, d hidden size, r LoRA rank, k top-k, T tokens per request, P prompt tokens, C chunk length, A adapters resident on a node, R receipts per anchor window, K cairns per window, V staked verifiers, p audit rate, m replicas per expert. Base forward cost per token is Θ(L·d²).

| Component | Cost | Notes |
|---|---|---|
| Fingerprint at intake (2) | O(L·d·r²) per expert, once | QR of d×r factors plus r×r SVD; GenKnowSub doubles rank, so 4× |
| Local Arrow per token (2.1) | O(L·(A·d + k·d·r)) | overhead vs base ≈ (A + k·r)/d. d=4096, k=4, r=16: A=100 is about 4%, A=1,000 about 26% |
| Batched adapter apply | O(B·L·k·d·r) per batch, memory O(A·L·d·r) | S-LoRA / Punica grouped matmul |
| Global hop per chunk (2.1, 2.9) | O(E·d) flat, O(√E·d) with families (2.8) | see fix 1 |
| Node migration | O(L·P·d² + L·P²·d) | one re-prefill; no KV transfer |
| Router trace (2.9.11) | O(T·L·k) to build | see fix 2 |
| Audit replay (2.9) | O(p·R·T·L·d²) per window | about p of fleet compute; 1% audit is about 1% overhead |
| VRF sortition | O(R) hashes per window, O(log V) per verifier draw | stake-weighted Fenwick tree |
| Conflict-graph filter (2.9.12) | O(deg²) per draw, ball of radius 2 | cache per window |
| Cairn anchor (12, 13) | O(K log K) build, O(log K) inclusion proof, O(1) Solana memo | |
| Manifest f (13) | O(K) per window incremental, O(all cairns) from genesis | see fix 4 |
| Canonical check | O(k log k) per expert (median of k verifies) | |
| Weights challenge (7) | O(E·m) inferences per window if every replica is challenged | see fix 5 |
| Intake drift check (3.4) | O(E·canary·inference) per intake, so O(E²) as a pool grows | see fix 3 |
| Fitness and UCB (14) | O(E) per window recompute, O(log E) per routing pick via heap | |
| Diversity metric (8) | O(n²) pairwise | use random-projection sketch, O(n) |
| Prototype storage | O(E·L·d) | E=10⁴, L=32, d=4096, int16: about 2.6 GB |

Scaling fixes found by this pass:
1. **Client global hop can't run the base model or hold every prototype** (now the definition in 2.1). Arrow scores hidden states, which a thin client doesn't have, and 2.6 GB of prototypes at E=10⁴ is too much to ship. Fix: the global hop scores pooled layer-0 embeddings of the prompt prefix (O(P·d), no model run) against one pooled prototype per expert. Clients fetch family centroids first, O(√E·d), then only the members of chosen families. Full per-layer prototypes live only on nodes, for local routing.
2. **A per-token trace is too big for a receipt** (now the definition in 2.3). T=1,024, L=32, k=4 at 34 bytes per pick is about 4.4 MB. Fix: per-token picks are leaves of a Merkle tree; the receipt carries only the root, O(1). An audit opens the chunks it samples, O(log(T·L)) per path. A replay recomputes everything anyway, since routing is deterministic from (slot, prompt, seed, manifest).
3. **The intake drift check is quadratic.** Checking every new adapter against every existing expert costs O(E²) over a pool's life. Fix: check only the nearest neighbours by prototype cosine (approximate nearest neighbour index, O(log E) lookup) plus a fixed random sample, so O(E log E) in total.
4. **f from genesis grows forever.** A new node would replay every cairn ever written. Fix: every M windows, anchor a manifest checkpoint hash. New nodes start from the latest finalized checkpoint and replay O(M·K).
5. **Weights challenges grow with E·m.** At E=1,000 and m=2, that's 2,000 inferences a minute. Fix: VRF-sample challenges at a rate q per replica per window, with q set so each replica is expected to be challenged once every H windows. Load is O(E·m/H). Detection of a fake replica follows the same 1 − (1 − q)^n curve as 2.9.13.

What dominates at scale: base inference, Θ(T·L·d²) per request. Every swarm mechanism above is linear or better in R, K and E after the fixes, and the audit adds about p of fleet compute. Local Arrow overhead is the one cost that grows with resident adapters A; keep A ≤ about d/10 per node and spread the rest across nodes through the global hop.

First test add-on: measure local Arrow overhead at A = 10, 100, 1,000 and trace Merkle build time at T = 1,024, and confirm both against this table.

## 17. Comparison: on-chain AI projects (Dec 16 2026 public claims)

Sources: Neuron Network's own posts and third-party replies on X (Dec 16). Figures marked (3p) are third-party claims not in the project's own text. "HoloIO spec" is this document if delivered; "HoloIO today" is what is live now.

| Axis | Brok | weights.sol | Neuron Network | Forever Magnet (IQ Labs) | HoloIO spec (if delivered) | HoloIO today | HoloIO launch day (18.5 gates met) |
|---|---|---|---| --- |---|--- | --- |
| Where weights live | Bitcoin inscriptions, 15.7M (3p) | Solana txs, 350M / 0.8B (3p) | Solana + own SVM rollup; 260K demo on Solana, live story on testnet | Solana, via IQ Code-In: compressed, SHA-256 verified files, plus BitTorrent web seeds (site); demo is Qwen3.5 0.8B Uncensored (X post) | off-chain content address (HF/R2); hash, lineage, trust in a Solana-anchored manifest | HF: HoloIO-1 5.25M, HoloIO-2 14.37M | same as today plus w17 LoRA experts, hashes in the first anchored manifest |
| Where inference runs | user's browser | user's browser | forward pass in txs on rollup (claim); characters on Neuron's servers (per Modzy) | user's browser, 15.9 tok/s in the demo (X post) | any staked node, GPU speed | local Macs + AMD; HoloIO-1 served at rpc.holosol.xyz/holoio/v1/run | HoloIO-1 on Stacc's nodes behind holo-gw; aichat.fyi keeps serving staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF, which is not a HoloIO model |
| Answer tied to a model | no | no | block replay (claim) | no; SHA-256 checks the file, not the answer | receipt: slot, manifest, f version, seed, router trace root; reproducible from receipt | HoloIO-1: Ed25519 receipt (model, input, output, body hashes; finalized slot), key pinned by Solana memo 4PQxcE… read via two RPC witnesses; replay exact per swarm run. Error calls get no receipt. Arrow traces not built | same as today: Ed25519 receipt under the node key pinned by memo, read via two RPC witnesses; a stranger can replay HoloIO-1 calls only (stress 320/320 mac1, 600/600 AMD Vulkan, 320/320 mac2 counting the one UDP timeout as a retry that matched, 19). Arrow traces are not replayable until 2.9 is built |
| Execution verified | n/a | n/a | reports prove key + signed claim, not execution (per TrakorAI) | n/a | optimistic: VRF-picked random audits, open challenge, slash ≥ bribe ÷ p | none live | no audits run: 2.9.3/2.9.12 assign no verifier to its owner's receipts, and only Stacc's keys have shown up. Receipts are signatures, not independent replays |
| Disputes / fraud proofs | none | none | not yet ("early") | none seen | retract within W, k verifiers, slashing | sim only | open challenge accepted; bounty only from a USDC escrow funded in the launch batch (operator-fronted, visible on-chain). If unfunded, no bounty |
| Bootstrap trust | inscription | tx | genesis + Solana checkpoints | file hash in a tx | anchored manifest checkpoint every M windows | two independent anchor memos finalized on Solana; signed hash list, not canonical (13) | operator-signed hash list anchored by Solana memo; not a canonical manifest (13 needs k outside verifiers) |
| Operators | none | none | observers replay, don't produce blocks | none for storage; site run by IQ Labs | paid servers + staked verifiers, both slashable | none by design (15.6); today only Stacc's keys post; cairn relay accepts any signed cairn, rejects forged | Stacc's nodes; domains stay unlisted until outside bonds bring p under p_max (18.4) |
| Upgrade control | immutable | n/a | live upgrade authority (per Modzy) | unknown | no admin; new f activates at a slot, client fork | f v1 pinned on paper; in practice whoever runs the only servers (Stacc) can change what they serve | f v1 pinned; still his servers, so admin in practice |
| Number of models | 1 | 1-2 | 3 live by their chart: 212K spend judge (Solana testnet), 260K stories (Solana mainnet), 362M SmolLM2 (their rollup, claimed live); 1.7B and 4B testing | 1 shown (0.8B) | open market of experts, Arrow-routed | 2 published; /v1/models lists holoio-1, gated by manifest slot (stale slot 409); HoloIO-2 held-out 90.37% | HoloIO-1 served; HoloIO-2 on HF only |
| Learning | static | static | static | static | forks + retrains, only verified results train or move trust | offline workers | no retrain until f can assign a verifier; a self-signed check never counts as verified |
| Coin role | none technical | none technical | pump.fun mint, gates nothing | none seen | HOLOIO: pump.fun launch; bond, verified-work vault, discounted x402 rail (18) | not minted | pump.fun mint; zero creator buy in the create tx; no bond does anything yet |
| Fitness / economics | token | token | token + agent wallets | free, "no limits" (X post) | fitness = verified quality × demand; x402 per call, lineage royalties | x402 live on holosol, 0 outside x402 buyers | x402 in USDC only; no HOLOIO discount or priority lane until outside verifiers bond |
| Privacy | local, private | local, private | on-chain public | local, private | prompts off-chain; receipts carry hashes | n/a | prompts off-chain; receipts carry hashes |
| Speed | device | device | Solana demo is chain-bound; rollup claimed ~16 s for a 599-tx poem, test path 760 s to ~20 s | device, 15.9 tok/s at 0.8B | GPU; overhead ≈ (A+k·r)/d + p | HoloIO-1 Vulkan 109 req/s on a 5.25M model | small models: fast, low quality |
| Outside users | n/a | n/a | crowd arrived with the pump.fun mint (Dec 15): ~300 followers, a few hundred holders, repo 0 stars, comparisons posted by call accounts | promo post: 25 likes, 2 reposts, 5 replies when seen (Dec 16) | paying callers whose results verify | 0 outside x402 buyers; card checkout $11 across 3 sessions, payers unknown | whoever the launch post brings; metric is outside verified paid calls |

Launch-day honesty: there is no operator role, but Stacc runs the only servers and holds the only keys. So audits do not run (the conflict rule assigns him no verifier), the first anchor is a hash list he signed, and the no-buy and fee-forwarding commitment (18.3) is his word. What a stranger can check is the replay of HoloIO-1. The launch post says exactly that.

Who occupies what, today vs design:


Forever Magnet (IQ Labs, seen Dec 16 on X; site forevermagnet.sol.site describes "serverless on-chain archives" via IQ Code-In, SHA-256 verified, with torrent web seeds; no model, inference or receipt is described on the site, so the model cells come from the X post). It is the weights.sol idea at 0.8B: biggest weights on a chain so far, nothing ties an answer to the model. Its demo is an uncensored Qwen3.5 0.8B. HoloIO is abliterated by default too (19); the difference is that a HoloIO answer is tied to its model and adapter by a signed receipt.

| | File on a chain | Math in public txs | GPU plus a slashable bond |
|---|---|---|---|
| Brok, weights.sol | yes | no | no |
| Forever Magnet | yes, 0.8B | no | no |
| Neuron | yes, the small one | claimed, not fraud-proven | no, the mint gates nothing |
| HoloIO spec | hash only | no, on purpose | designed |
| HoloIO today | two HF repos; hashes in Solana memos | no | no (signed replayable receipt, no bond) |

A replayable receipt moves exactly one row (answer tied to a model), and only if a stranger can recompute it. It does not move weights, operators, fraud proofs or the coin.

Positioning:
- The pitch and goal: see Goal at the top.
- Versus Brok and weights.sol: they store a file; nothing ties an answer to the model. Today HoloIO ties an answer to a model for HoloIO-1 at one URL, replayable by anyone; nothing else it serves is tied. The design extends that to every answer, with a manifest slot and audits.
- Versus Neuron: Neuron claims execution in public transactions on a rollup it sequences; only the 260K mainnet demo is independently checkable, and the rollup's replay is claimed, not fraud-proven. HoloIO's design keeps execution off-chain and would get security economically (commit, random audit, slash); none of that is shipped. This is a design difference, not a result. Neuron's open gaps (no fraud proofs, no operator challenges, reports that prove keys not execution) are exactly what sections 2.9 and 13 specify.
- Audience: Neuron's public is its token tape, not operators or users; two outsiders (TrakorAI, Modzy_khs) did real technical review and both found the verification gaps. HoloIO has the same exposure in reverse: no token crowd and no outside buyers yet. The honest metric for both is verified paid calls from strangers, not followers or holders.

Scoreboard (Dec 17, verified live except where marked):
- **Hit, one row:** answer tied to a model. Only HoloIO-1 at rpc.holosol.xyz/holoio/v1/run has a receipt a stranger can check under a key pinned on Solana; Neuron's block replay is a claim on a rollup it sequences.
- **Not a hit:** rule changes. f v1 is pinned, but the only servers are Stacc's, so in practice he controls what is served. That does not beat Neuron's upgrade authority; it is the same shape.
- **Not a comparison:** speed. Post the number (HoloIO-1, Vulkan, 109 req/s, 5.25M parameters) and nothing about theirs.
- **Their win:** weights on a chain. Brok and weights.sol have it. Stop there.
- **Miss:** execution checked, until an outside key posts verify cairns on live receipts.
- **Miss:** model size (5.25M and 14.37M vs 15.7M to 362M). The ladder (19) is the answer.
- **Wrong score:** crowd. The metric is outside verified paid calls; there are 0.
- Post only the hit row, stated narrowly: HoloIO-1, 5.25M, replayable by anyone, key on Solana.

## 18. The coin

Chain: **Solana.** Every swarm primitive already lives there: the anchor clock (13), finality, the stake program read by 2.9.8, x402 settlement via PayAI, and Token-2022. A second chain would add a bridge, which is the largest attack surface in the system.

Coin: **HOLOIO ($HOLOIO), on Solana, launched on pump.fun (18.3).** Named for the HoloIO models already public on HF, so the ticker and the verifiable artifact share a name. Qwencoin is a separate, older project and plays no part here: cairns travel on any transport (12), Sybil resistance is HOLOIO stake only.

### 18.1 Why the coin has to exist
Payment does not need it: users pay in USDC over x402 and that stays the demand signal (0). The coin exists because the security model needs a **slashable bond the swarm pays out for verified work and burns on fraud**:
1. **Serve:** a node must bond coin to be routable (2.9.8 stake floor). No bond, no traffic.
2. **Verify:** verifiers must bond coin to be VRF-assigned audits (2.9.3).
3. **Challenge:** a challenge posts a bond, returned plus bounty β if upheld, burned if frivolous.
4. **Cairn tier:** staked keys get the swarm rate limits (12); anonymous keys keep public limits.
5. **Slash and burn:** every slash burns (1 − β) of the bond. Cheating reduces supply.

SOL or USDC could also be bonded, but then misbehaviour transfers value to nobody in particular and the swarm can't pay for its own security. A native coin lets the work vault (18.3) pay verifiers and challengers before USDC fee revenue exists.

### 18.2 Value: fees, not forced demand
- The coin is **never required to buy a call.** Forcing users to buy the token to use the product makes token demand come from the gate, not from use.
- A fraction φ of every USDC fee (default 20%) goes to bonded stake, paid per window to nodes and verifiers pro rata to **verified** work, not stake size. The coin's value is the right to earn that flow; it rises only if strangers pay for checked results.
- The rest of the fee follows 6: routed-weight split to experts, royalties up lineage.

### 18.3 Launch rail and issuance (pump.fun, fixed supply)
On Solana the distribution and marketing rail is pump.fun: the ticker is discovered there, trades on the curve, then migrates to PumpSwap. The coin launches there. That fixes supply (1B, mint authority revoked, no freeze) at launch, so "proof of verified work" is funded from flows, not minting:
- **Work vault:** a program PDA that f pays out from each anchor window to verified routed weight, upheld audits, upheld challenges and the exploration budget ρ (14). PoW hashes, holders and unverified paid calls earn nothing.
- **Vault inflows:**
  1. pump.fun creator fees (curve) and PumpSwap creator fees (after migration), routed to the vault. If pump.fun lets the creator be set to the PDA, do that; otherwise the creator wallet forwards to the vault by a public crank every window, and any gap is visible on-chain;
  2. buybacks from the φ share of USDC fees (18.2), sent to the vault instead of to stakers once the vault is below its target runway.
- **Burns:** slashes burn (1 − β); that is the only deflation, so supply falls only when someone cheats.
- **Zero initial supply:** no dev buy, no team allocation, no presale. The vault starts empty and every coin in circulation was bought on the curve. Stacc's own nodes buy and bond like anyone else. Zero creator buy inside the create transaction is a fact in that transaction. Everything after it is a commitment: Stacc will not buy and will forward creator fees every window. That is the operator's commitment. It is enforced only when the creator is the vault PDA. Otherwise a missed crank is a broken promise, visible on-chain, and not a slash, because f does not hold the key.
- **Vault conversion:** creator fees arrive in SOL. Each window a public crank spends them buying HOLOIO on the curve (PumpSwap after migration) into the vault, capped at 1% of the window's pool depth to bound price impact. So vault size tracks trading activity, and its buys are visible on-chain.
- **Cold start:** with an empty vault, the first windows pay nothing in HOLOIO. Verifiers and challengers are still owed their share of slashes (β), and the φ share of USDC fees is paid to bonded verified work in USDC until the vault holds 30 days of runway. Nobody is paid from coins that were never bought. Challenge bounties before fees exist come only from a USDC escrow funded in the launch batch by the operator; if it is not funded, there is no bounty.

Why this is meant to make the coin integral: holding it earns nothing; bonding it and doing verified work does. That use exists only once two things exist: an outside verifier (so audits can be assigned) and 7 days of pool trades (so the TWAP, and therefore p, is defined). Until then the coin's only use is resale, and a challenge against an unbonded serving key seizes nothing; the receipt is only marked failed.

### 18.4 Security doesn't follow the price down
Bonds are in coin, so security falls with the price unless the protocol reacts. At each window, f reads bond value from a 7-day TWAP of the coin/USDC pool and sets per-domain audit rate p = kickback_cap ÷ bond_value (2.9.8), clamped to [1%, p_max = 10%]. If p would exceed p_max, the domain stops listing new experts until bonds catch up. Warm-up: until the pool has 7 days of trades the TWAP does not exist, p is undefined, and no domain lists; f never falls back to spot. A price crash raises audit cost, which is bounded; it never silently lowers the bribe threshold. TWAP manipulation cuts the other way: pumping the price lowers p, so the TWAP window must be longer than W and the challenge path (2.9.5) stays open at any p.

### 18.5 Launch order
1. First test (10) on devnet with a test mint: bond, slash, burn, bounty and vault payouts all exercised.
2. Gate 1 live: a replayable receipt on the one HoloIO-1 URL (15.1). Launch on pump.fun only after this, so the first post with the contract (CA) links to something a stranger can check (a receipt they can replay), not a roadmap.
3. Launch: create with zero dev buy and the vault as creator-fee route (or the crank in 18.3); publish the vault PDA, the f version and the receipt endpoint in the launch post.
4. Bonding opens immediately but does nothing yet: with no 7-day TWAP, p is undefined and no domain lists, and with no outside verifier no audit is assigned. f must not substitute spot for the TWAP. The launch note says it plainly: day one the coin is a tape, the check is HoloIO-1 replay, and a bond starts to mean something only after an outside verifier and the TWAP both exist.

### 18.6 Comparison axis (17)
Neuron: pump.fun mint on launch day; coin gates nothing technical; crowd is the tape. HoloIO's own tape bait: a standing HOLOIO discount (18.7) and a priority lane (18.8.5) are bids for the same audience, since the rational payer buys the coin. Both stay off until outside verifiers bond. HoloIO: same rail, different coin role: the bond the verification model depends on, paid only for verified work, burned on fraud. The metric to publish beside price: bonded supply, verified calls per window, outside payers.

Open parameters: φ = 20%, β = 50%, vault payout = vault balance ÷ 210,240 windows (about 146 days at 1-min anchors, so payouts decay as the vault drains unless fees refill it), p_max = 10%, TWAP 7 days (curve price before migration, PumpSwap pool after).

### 18.7 x402 rail: HOLOIO in accepts[] (off at launch; on once outside verifiers bond)
Every 402 response lists HOLOIO beside USDC (and SOL where offered) in accepts[], priced lower:
- price_holoio = price_usd × (1 − d) ÷ TWAP_usd(HOLOIO), recomputed each anchor window, quoted with the window's slot so a stale quote is refused.
- d is the coin discount, default 20%, clamped to [0, 40%]. It shrinks automatically when the 1-hour spot deviates from the 7-day TWAP by more than 15% (manipulation guard: a pumped spot can't buy calls cheaply).
- Destination: HOLOIO paid for calls splits 50% to the work vault (refills 18.3) and 50% burned. Experts still get their routed-weight share in USDC terms, paid from the vault at TWAP.
- The demand signal is unchanged (0): a call paid in HOLOIO is demand, never verification or trust.
- Settlement: x402 "exact" scheme with asset = HOLOIO mint, through PayAI. Confirm PayAI settles arbitrary SPL mints (and Token-2022 if the pump mint is Token-2022) before shipping; if not, holo-gw settles that scheme itself against the same receipt.
- Never required: USDC always remains in accepts[].

### 18.8 Other uses (none sells routing or trust)
1. **Expert bounties:** anyone posts a task cairn (12) with HOLOIO escrowed for the first expert that becomes canonical (13) in a named domain at a named eval bar. Pays for supply where demand exists.
2. **Agent wallets:** cairn workers and agents pay each other's x402 calls in HOLOIO at the discount; agent-to-agent traffic settles without USDC hops.
3. **Eval-set bonds:** contributors bond HOLOIO behind held-out eval sets; slashed if the set is shown to be leaked into training data (retract with proof).
4. **Personal-lane training (4):** browser or node training jobs priced in HOLOIO at the discount.
5. **Priority lane** (off at launch, same condition as 18.7): callers paying in HOLOIO get queue priority at equal price, never a different route or expert. Routing stays a pure function of (slot, prompt, seed, manifest).
6. **Relayer and checkpoint pay:** anchor relayers and manifest-checkpoint publishers (16 fix 4) paid per window from the vault.
Excluded on purpose: buying routing weight, buying trust, buying canonical status, buying audit exemption. Each would turn dollars into truth, which section 0 forbids.

## 19. Model ladder (ongoing)

Goal (Stacc, Dec 17): outpace frontier models on effectiveness quickly, even if not on efficiency. Effectiveness is scored per task family: the routed swarm (rung plus specialists) against a named frontier model on the same public benchmark items, fresh seed, same scoring script, both runs published. A family counts as passed only when the swarm's score is higher; a claim names the family, the frontier model and its date, never "beats frontier" in general. The scoreboard lists families passed and families still behind. Specialist fleets are pointed at the families still behind first.

Standing item: keep shipping bigger HoloIO models, one at a time. The next rung starts training only after the current rung is published; nothing is skipped and two rungs never train at once.

Rungs (target params, about 3x per step): HoloIO-1 5.25M (served), HoloIO-2 14.37M (HF), HoloIO-3 48.1M, HoloIO-4 ~150M (first rung past 100M: the section 17 eclipse row), HoloIO-5 ~500M, then 1.5B and on while hardware allows.

A rung is published only when all hold:
1. **Held-out score beats the previous rung** on a fresh seed never used in training or tuning, at equal or wider task coverage. Reported per task, weak tasks named.
2. **Exact replay:** output bytes identical on the reference kernel across at least two hardware families (Apple Metal and AMD Vulkan today), run by two different machines. Fixed-point or integer kernels and a fixed reduction order are the default, because float nondeterminism grows with size. A rung that only replays approximately is published as "approximate" and does not take the receipt row. A transport failure (timeout, dropped packet) is not a mismatch: retry the same input, and it counts only if the retry returns identical bytes. Only a returned output that differs fails the rung.
3. **Served with a receipt:** /holoio/v1/run accepts it, model_sha in the Ed25519 receipt, listed in /v1/models under a new manifest slot.
4. **Pinned:** model_sha and the serving key in a Solana memo, read through two RPC witnesses (15.1, 15.6).
5. **Public record:** HF card (eval table, replay evidence, lineage to the previous rung) and GitHub pushed before the rung is called published.

Compute: until the base below holds, rungs train on the swarm's machines (two Macs, AMD), one at a time. Once it holds, every rung trains on one rented hourly GPU, sequentially (RunPod now; Cherry GPUs are portal-ordered, 24 to 72 hours); local machines do data prep, eval and the replay check.
Base: every section 15 item that needs no outside party passes live (Ed25519 receipt, two-witness key pin, anchors, slot-pinned /v1/models), the HF token works, and the swarm's own replay check (scripts/verify_holoio1.py, rerunning HoloIO-1 against live receipts) exits OK. Items that need an outside key (live audits, item 3) are excluded: they are the execution miss, and the ladder does not wait for them.
Budget: picks hours, never the rung. Rungs go in order at about 3× per step; none is skipped. Cap = min(half the Cherry balance, balance minus 30 days of the live servers holosol-lt-1 and holosol-chi-1, which bill the same account), read once at start, applies to Cherry spend; RunPod spend is capped at half the RunPod balance, entered by hand because its API shows no balance; the cairn records the balance, both terms and the cap. Cherry cannot see this cap, so the provisioning script enforces that one number: it keeps a running total of GPU server cost and refuses to provision or extend when the next block of hours would pass it. When the cap is reached, the current rung finishes on local machines if it fits there; otherwise it stops.
Each GPU server: provision, train, copy the checkpoint off, then delete it before the next rung starts. It does no eval or replay: those run on the Mac and the AMD box, the two hardware families rule 2 needs. Build machine only: it serves nothing and is never the published endpoint. Kill it if its log is empty for 15 minutes. Record server id, hours and cost in the rung's cairns and HF card. Each rung's training run, eval and replay results are written as cairns (12), so a verifier f assigns can rerun them once one exists.

Base default (Stacc, Dec 17): abliterated by default. Abliteration ships as the rank-1 refusal-ablation adapter on the stock base (Litmus, Goal), so the stock weights stay pinned and the receipt names base and adapter. Quantized repos are never bases; quantize after training, for serving only. Specialist fleets (per base): one rung trains at a time, but every idle machine trains specialists. A specialist is a LoRA adapter on a fixed base, fingerprinted for Arrow routing and claimed by a signed holo/cairn/1 cairn through hfindex intake (gate 7). Bases are picked from hfindex, not by hand: the bases with the most new adapters and downloads in the last 7 days (/hfindex/bases, /new, /counts), plus published HoloIO rungs (an unpublished rung is not a base). Each base gets a fleet of specialists, one per task family where it scores weakest on a public benchmark (measured, never by hfindex coverage), trained in parallel across machines. No two machines train the same thing: each claims a base, family and seed in a cairn before it starts, and a second claim on the same triple is dropped. A specialist that beats its base on a fresh seed is a candidate, not listed: the trainer's own score is not a listing. It is listed only after a machine that did not train it reruns the score and the exact-replay rule holds; quantized repos stay out. Specialists never block or delay the next rung.

Bench speedrun (Stacc, Dec 17): the bench loop needs no new gate; it needs exact-served models. Order, each step starts when the one before it ships:
1. Bench harnesses on holosol-chi-1 (each suite's official harness, pinned to the commit its cited frontier number used), pointed at /holoio/v1/run. First cycle runs HoloIO-1 on the full index plus its 11 protocol families. On general suites a 5.25M protocol model scores near chance; that is the honest first row, and it proves the loop, the cairns, the USD, token and time-to-done columns, and the /holoio/v1/bench endpoint.
2. HoloIO-2 ported to the integer reference kernel, replayed byte-exact on two hardware families, served, benched.
3. Qwen3.5-0.8B with its abliteration adapter on the integer CPU kernel, replayed on Mac and AMD, served, benched: the first row that says anything about general capability.
4. Each listed specialist, then each published rung, joins the loop the cycle after it is served.
Bench index over time: the index is a dated file (bench_index.json, also a cairn); every add, harness change or saturation mark is a new dated entry, so the time series of what was measured and when is public. Site rules for holoio.app live in SITE.md; the site shows a bench table only after a finished cycle.

Serve more, exact only (Stacc, Dec 17): every model the swarm serves replays byte-exact; nothing is served with an approximate receipt. Route to more models: the integer reference kernel HoloIO-1 already replays on (int8 weights, int32 accumulation, fixed reduction order, greedy decoding, no batching across requests), run on CPU so Apple, AMD and x86 produce the same bytes. Order: HoloIO-2 first (14.37M, on HF, port to the reference kernel, replay on two hardware families, then serve), then Qwen3.5-0.8B with its abliteration adapter, then each listed specialist. Integer quantization here is for serving only and is part of the pinned model_sha. Slow is fine: time to done is published beside the score, and effectiveness comes first. aichat.fyi's model stays a separate product until it passes the same replay.

Two runners, always (Stacc, Dec 17: "I want two bench runners 24/7 in case one hangs for no reason"). Two bench runners run at all times, on two different Cherry boxes (chi-1 and lt-1), both active, never one standing by. They pull items from one shared queue with leases: a runner leases an item for a fixed time, scores it, publishes the signed result, then takes the next. A lease that runs out goes back to the queue, so if one runner hangs, the other picks up its items within one lease period and the cycle never stops. Each runner runs under systemd with Restart=always and a watchdog: a runner that publishes nothing for 10 minutes while items wait is killed and restarted, and the restart is logged on the bench page. An item is published once; if both runners score it, the second result is kept as a replay check, and if the two differ the row says so. Status shows both runners: box, last item, last heartbeat.

Cherry boxes (Stacc, Dec 17: "u can use my cherryass resources to do holoio idgaf"): holosol-lt-1, holosol-chi-1 and fullstacc-radio all run HoloIO work (bench cycles, CPU eval, replay, specialist training, exact-kernel ports) on any capacity their live services leave. New hourly rentals still spend from the half-balance budget. Generator check (v0.45): before a rung trains on generated data, count distinct examples the generator produces over the planned steps and publish it. Training loss near zero on data billed as fresh means the generator repeats; stop at the step 10k checkpoint if its fixed-seed score is under the bar. Keys on servers (v0.45): only the receipt signer and the memo-pin wallet; a keypair holding funds stays off every server. Whole index every cycle (Stacc, Dec 17: "more becnhes lol wtf", "whohle ass alklbenches"): from the next cycle on, every suite in the bench index runs, not a sample. Install order, all started now and in parallel across lt-1, chi-1 and fullstacc-radio: (a) lm-evaluation-harness suites, which need no extra install beyond datasets: MMLU-Pro, GPQA Diamond, SuperGPQA, GSM8K, MATH-500, BBH, ARC-Challenge, MuSR, IFEval, TruthfulQA, HellaSwag, WinoGrande, PIQA, MGSM, Global-MMLU, MMMLU, MedQA, LegalBench, RULER, LongBench v2; (b) suites with their own repo: HLE, LiveBench, LiveCodeBench, HumanEval+/MBPP+ (evalplus), BigCodeBench, CRUXEval, BFCL, IFBench, ZebraLogic, SimpleQA, FACTS Grounding, XSTest, OR-Bench, Aider Polyglot, AIME/HMMT/Omni-MATH; (c) Docker agent suites: SWE-bench Verified/Pro, SWE-rebench, Terminal-Bench, Agents on Rails, tau2-bench, GAIA, BrowseComp, WebArena, AppWorld, OSWorld, ARC-AGI-2. A suite whose harness is not installed yet still gets its row, marked harness pending, never dropped. The other-side column reads HoloIO only for protocol families and Unmatched only for a public suite whose published number is not yet matched. Per result, not per cycle (Stacc, Dec 17: "it upddates results per restults not endofccyle"): each item's signed result is published the moment it is scored, and /holoio/v1/bench and holoio.app/bench show running totals per row (passed so far, items so far, USD and time so far, marked running) with an SSE or polling feed. A cycle never holds results back for its end; the cycle id only groups them. Any MIME in, any MIME out (Stacc, Dec 17: "if he i/o u can prepost process ne mime/tool"): HoloIO is the I/O layer, so a rung never has to take a type natively. A pinned pre-processor turns any input MIME into what the rung reads (OCR, layout parse, image captioner, ASR, PDF and table extract, code execution), and a pinned post-processor turns its output into any MIME or tool call (JSON schema, function call, image, audio, file). The system under test is the whole pipeline, and every bench row names it. That opens the multimodal and audio rows now instead of waiting for an image-taking rung: MMMU, MathVista, ChartQA, DocVQA, OCRBench, plus audio suites. Exact replay holds only if every stage is deterministic: each pre and post processor is pinned by weight hash and version, runs greedy on the integer CPU path, and its hash goes in the hr1 receipt beside the model hash. A stage that cannot replay byte-exact runs as unserved, bench only. Never parked (Stacc, Dec 17: "nothing is parkked, do not park holoio"): no HoloIO lane pauses for any other project (fullstacc, music, sites). Another project that needs a machine takes its spare capacity, never the HoloIO lane on it. Throughput rule: the ladder never pauses for launch work, and launch work never waits for the ladder. If a rung fails a check, fix and retry the same rung; do not start the next.

## 20. I/O protocol inventory

Stacc, Dec 17: "if he i/o u can prepost process ne mime/tool we need an inventroy of which protocol/spec/standard, ie openai anthropic ass streaming ass all whole shebang". HoloIO is the I/O layer, so it speaks every way a client talks to a model and every way a model talks to a tool. Each row is an adapter in front of the same routed swarm: request in, translated to the internal call, answer translated back in the caller's own format, streaming included. Every adapter returns the hr1 receipt (header on HTTP, a final event on streams). Status starts at Not yet for every row; a row goes live only when the official SDK for that protocol passes its own test calls against it. Each adapter is built from the provider's current public docs, pinned by date in its row.

**Chat and completion APIs (client to model)**

| Protocol | Endpoints | Streaming |
|---|---|---|
| OpenAI Chat Completions | /v1/chat/completions, /v1/completions, /v1/models | SSE `data:` chunks, `[DONE]` |
| OpenAI Responses | /v1/responses (input items, tools, reasoning, background) | SSE typed events (response.output_text.delta etc.) |
| OpenAI Realtime | WebSocket and WebRTC sessions | bidirectional events, audio frames |
| Anthropic Messages | /v1/messages, /v1/messages/count_tokens, /v1/messages/batches | SSE: message_start, content_block_start/delta/stop, message_delta, message_stop, ping |
| Google Gemini | generateContent, streamGenerateContent, countTokens, Live API | SSE or JSON array stream; Live over WebSocket |
| Ollama | /api/chat, /api/generate, /api/tags, /api/embed | NDJSON lines |
| llama.cpp server / vLLM / TGI / SGLang | OpenAI-compatible plus native /completion, /generate | SSE |
| Hugging Face Inference | task endpoints (text-generation, chat, embeddings, ASR, image) | SSE for text-generation |
| Cohere, Mistral, Groq, Together, DeepSeek, xAI, OpenRouter | each native chat API (most are OpenAI-compatible) | SSE |
| AWS Bedrock Converse, Vertex AI, Azure OpenAI | Converse and ConverseStream, Vertex predict, Azure deployments path | event stream, SSE |

**Modality APIs (any MIME in, any MIME out)**

| Kind | Protocols |
|---|---|
| Embeddings | OpenAI /v1/embeddings, Gemini embedContent, Cohere embed, Ollama /api/embed |
| Speech to text | OpenAI /v1/audio/transcriptions and translations, Whisper-compatible servers, Deepgram-style streaming WebSocket |
| Text to speech | OpenAI /v1/audio/speech, ElevenLabs-style streaming |
| Images | OpenAI /v1/images/generations and edits, Gemini image output |
| Files and batch | OpenAI /v1/files and /v1/batches, Anthropic batches, Gemini Files |
| Moderation | OpenAI /v1/moderations |
| Rerank | Cohere /rerank, Jina-style rerank |
| Input encodings | JSON, multipart/form-data, base64 and data: URLs, remote URLs, raw bytes with Content-Type |

**Tool and agent protocols (model to tool, agent to agent)**

| Protocol | Scope |
|---|---|
| Function calling | OpenAI tools and tool_calls, Anthropic tool_use and tool_result, Gemini functionDeclarations, parallel calls, tool_choice |
| Structured output | JSON Schema (OpenAI response_format, Anthropic tool schemas, Gemini responseSchema), grammar-constrained decoding (GBNF) |
| MCP | client and server, stdio and Streamable HTTP, tools, resources, prompts, sampling, elicitation, server card |
| A2A (Agent2Agent) | /.well-known/agent-card.json, tasks, streaming updates |
| Agent Client Protocol and AG-UI | editor and UI agent event streams |
| OpenAPI | any OpenAPI 3 service as a tool |
| x402 | HTTP 402 payment for every paid call, PayAI facilitator, Solana settlement (Coinbase CDP excluded) |
| Discovery | llms.txt, /.well-known/x402.json, MCP server card, A2A agent card, /v1/models |

**Transport and framing**

SSE, WebSocket, WebRTC, NDJSON, gRPC, HTTP/2 chunked, plus the Vercel AI SDK data stream protocol. Every stream carries the same final receipt event.

**Model and template formats (served or imported)**

safetensors, GGUF, ONNX; chat templates (Jinja from tokenizer_config) applied exactly as the base model's repo ships them; LoRA and rank-1 adapters as safetensors.

**Bench tie-in**

Each adapter gets its own conformance row in the bench: the official SDK's request and response round trip, streaming event order, tool call round trip, and error shapes, scored pass or fail with time to done and cost like any other row. The other side for these rows is HoloIO only.

### 20.1 Organs, should be, can be (v0.49, Stacc Dec 17: "which bits are organs/canbe/shouldbe")

Organ = HoloIO is broken without it. Should be = next after organs, ranked. Can be = only if a caller asks or it is free.

| Tier | Item | Why |
|---|---|---|
| Organ | hr1 receipt on every success, on every adapter and transport | it is the product |
| Organ | SSE, WebSocket, WebRTC, NDJSON, gRPC, Vercel AI SDK stream (Stacc: "these ones fr forsure") | every caller reaches us on one of these |
| Organ | OpenAI Chat Completions shape | most clients and every OpenAI-compatible provider speak it |
| Organ | Open Responses (openresponses.org, the open multi-provider spec of OpenAI's Responses API) | one adapter covers Responses plus every runtime that adopted it |
| Organ | Anthropic Messages, full SSE event set | second most used client shape |
| Organ | JSON Schema 2020-12 and grammar-constrained output, greedy | exact replay needs constrained decode on the integer path |
| Organ | MCP 2026-07-28: stdio and Streamable HTTP, `server/discover`, stateless (no session id, no initialize), MRTR, `resultType`, cacheable lists with `ttlMs` and `cacheScope` | the current MCP revision; it is stateless, which fits signed replay |
| Organ | x402 through PayAI | the only payment rail |
| Organ | Discovery: llms.txt, `.well-known/x402.json`, MCP server card, A2A agent card | callers and crawlers find us here |
| Organ | safetensors plus the repo's own Jinja chat template, byte-exact | weights in, template exact, or replay fails |
| Should be | Gemini generateContent plus streaming | third client shape |
| Should be | Ollama and llama.cpp server shapes | local tooling points at these |
| Should be | Function calling in OpenAI, Anthropic and Gemini shapes | tool use is half the bench |
| Should be | A2A (Linux Foundation) | agent to agent calls |
| Should be | MCP tasks extension (`io.modelcontextprotocol/tasks`, polling with `tasks/get`) | long jobs such as a bench cycle |
| Should be | MCP Apps extension (UI resources) | the bench and receipt render inside MCP hosts |
| Should be | OpenAPI 3.1 description of every route | any OpenAPI tool loader gets us for free |
| Should be | OpenTelemetry GenAI conventions, `traceparent` in MCP `_meta` | time to done measured the same way callers measure it |
| Should be | Embeddings and rerank | cheap, benchable, exact |
| Should be | GGUF export | llama.cpp and Ollama users run HoloIO locally and replay |
| Can be | OpenAI Realtime, Gemini Live | needs an audio organ first |
| Can be | Speech to text, text to speech, images | through the MIME pipeline, stage hashed |
| Can be | Files and batch endpoints | bench cycles already batch internally |
| Can be | Cohere, Mistral, Groq, Together, DeepSeek, xAI, OpenRouter native shapes | most accept the OpenAI shape already; add only where they differ |
| Can be | Bedrock Converse, Vertex, Azure shapes | only for callers who already wrap those |
| Can be | Agent Client Protocol, AG-UI | editor and UI agents |
| Can be | ONNX export | only if a runtime asks |
| Can be | Other agent payment protocols (AP2, Stripe ACP, MPP) | only if PayAI supports them; x402 stays the rail |
| Dropped | MCP HTTP+SSE legacy transport, Roots, Sampling, Logging | deprecated in MCP 2026-07-28 |

MCP 2026-07-28 removed SSE resumability: a broken stream loses the request. HoloIO's own SSE keeps per-result event ids anyway, because bench results stream per item (v0.47) and a reconnect resumes from the last signed item.

### 20.2 Bench digest (v0.49, Stacc Dec 17: "human readable digest whole thing by bench by row")

`holoio.app/bench` opens with a digest, then the table. Both are generated from the cycle JSON, never hand written.

Digest, top of page, plain sentences:
1. Cycle id, when it started, how far it is (suites done of suites in the index, items scored of items total), still running or finished.
2. Which model, which seed, which boxes ran it, what it cost so far in USD.
3. Counts only: suites with an outside number to compare, suites HoloIO only, suites with harness pending.
4. Biggest change since the last finished cycle, as a number, with no adjective.

Each row gets one plain line under its numbers:
- what the suite tests, in under 15 words, from a fixed description file per suite;
- score as passed of total and as percent;
- the outside number with its source and date, or why there is none (HoloIO only, harness pending, not matched yet);
- harness and shot count, and a note if the published number used a different setting;
- 13-gram overlap count, or "overlap unchecked";
- a link to the failed items for that row.

Banned words stay banned: beat, win, frontier, best. No winner colour.

## 21. HoloIO Userland (formerly Sole): Qubes + Omarchy userland

Goal: ship one bootable ISO per abliterated base model. A Qubes-style compartmented, Omarchy/Hyprland-style userland whose only required user is the shipped AI. No human in the loop is ever required; a human at the console/desktop may steer or nudge, never a gate. Privacy first, abliterated first, no operator. Network is a capability, not an assumption: the first task probes whether connectivity exists and gets online if possible; works offline if it cannot. All dependencies are baked at build time (minimal-first, larger ISOs allowed). This folds Qubes + Omarchy into HoloIO as its userland (`staccDOTsol/holoio-userland`).

Invariants:
1. **Abliterated-only.** Build fails unless `/etc/holoio/model.json` declares `abliterated: true` and the model file matches its pinned sha256, source repo, revision and license. Non-abliterated bases are rejected.
2. **HoloIO-only.** The agent speaks `holo/cairn/1` cairns and `hr1` Ed25519 receipts. Keys, boot cairn and turn receipts live under `/var/lib/holoio/`; offline receipts use `slot: 0` and `offline: true`. No outside agent stack.
3. **Online-capable, never network-dependent.** No package fetch, no DNS dependency, no sshd, no operator. If hardware, baked kernel modules and DHCP work, init brings an interface up with baked tools so the first task can get online; otherwise the AI proceeds offline. E2E also runs `--network none` to prove offline operability. No runtime downloads or updates; every dependency is at get-go.
4. **Only user is the shipped AI; no human in the loop ever required.** A tiny root init mounts `/proc`, `/sys`, `/dev`, chowns `/home/ai` and `/var/lib/holoio`, locks root, then starts `userland_agent.py` as user `ai` (uid 1000) and waits. No getty, no login shell, no operator role. The workspace is `/home/ai/workspace`; the AI's shell tools run as `ai`.
5. **Capability compartments (Qubes pattern inside the image).** Signer process holds the Ed25519 key and receipts. Model and tool commands run in Bubblewrap compartments: read-only root, private `/tmp`, hidden `/var/lib/holoio`, isolated user/PID/IPC/UTS/net namespaces, cleared environment, per-command timeout. Network is a separate capability granted only when online was established.
6. **Human console optional steering, never a gate.** A human at serial/console may type a line to nudge the AI. With no human, the baked boot task runs and the AI continues. Input goes only to the agent, never to a login shell.
7. **One ISO per base model.** The builder takes a pinned model manifest and emits a base-named image; different bases differ by model bytes and manifest with the same minimal kernel, init, userland agent and receipt format.
8. **Boot identity.** The agent reads `/proc`, `/sys`, block devices and network state, signs a boot cairn with its Ed25519 key, records the hardware fingerprint, and labels its compartment/online capability.
9. **Reproducible artifacts.** Build produces Docker/OCI multiarch image, Alpine `linux-virt` kernel, custom initramfs, GRUB ISO, rootfs tarball, SHA256SUMS and E2E JSON. Rebuilds on every upstream push via GitHub Actions.

Omarchy + Qubes evaluation: evaluated `achevalier-dev/omarchy-qubes` (MIT, early, README says VM path not run end to end; host stays networked desktop; clipboard/loopback gaps) and `jampick/omarchy-dispvm` (MIT, strong disposable-browser microVM with per-window VPN/Tor and tests, but browser-only). Neither is complete enough to fork; we roll our own HoloIO Userland, credit both, borrow their patterns (colored borders/disposables, KVM qube UX, honest threat model). Eval: `docs/OMARCHY_QUBES_EVAL.md` in the repo.

Boot flow: kernel -> `/init` (tiny root supervisor) -> mounts, ownership, opportunistic network bring-up with baked modules/tools -> `su-exec 1000:1000 userland_agent.py` (only user process) -> load/create Ed25519 key -> hardware/network probe + signed boot cairn -> llama.cpp completion on `/etc/holoio/boot.task` (probe online; get online if possible; else proceed) -> signed `hr1` receipt + optional ```` ```sh ```` tool block in a bwrap compartment -> optional console nudge lines -> each turn writes a receipt. No human in the loop is ever required.

Artifacts: repo `staccDOTsol/holoio-userland`; GHCR image `ghcr.io/staccdotsol/holoio-userland:qwen3.5-0.8b-abliterated`; release ISO, initramfs, `vmlinuz-virt`, SHA256SUMS, Docker and QEMU E2E JSON. First base: Qwen3.5-0.8B abliterated Q4_K_M, pinned sha256 `9d1fb8d52e9be4e3c59188a38c14ff2d3d5e0a5790ac26207fbf9eda815a1be9` from `mradermacher/Qwen3.5-0.8B-abliterated-GGUF` commit `c6e6487a2beee3a7aac559528a20fa88dbc8aa2e` (apache-2.0).

Acceptance: container E2E and QEMU boot E2E both all true: user `ai`/uid 1000, root locked/no login prompt, boot cairn verifies, model sha matches, non-empty model reply, `hr1` signature and body sha verify, bwrap compartments present. Offline container run uses `--network none`.

Non-claims: not a hardened boundary against a human with physical console access; no hardware attestation; model behavior depends on the pinned base.

## Changelog

- v0.53 (Dec 17): HoloIO Userland (formerly Sole): Qubes + Omarchy userland, capability compartments via bwrap, all deps at get-go, online-capable not offline-assumed, no human in loop ever required; repo renamed staccDOTsol/holoio-userland; evaluated omarchy-qubes + omarchy-dispvm.

- v0.52 (Dec 17): privacy-first, abliterated-first, no-operator positioning; HoloIO site mirrored on Tor onion; bootable Sole first task probes online but everything needed is baked at build time.

- v0.51 (Dec 17): section 21, HoloIO Sole bootable single-AI OS: abliterated-only, HoloIO-only, offline minimal image where the only user is the shipped AI; optional human console nudge never a gate; one ISO per base model.

- v0.50 (Dec 17): two active bench runners on two boxes, shared leased queue, watchdog restart.

- v0.49 (Dec 17): 20.1 organs, should be, can be, with MCP 2026-07-28, Open Responses, MCP Apps and tasks added from research; transports confirmed as organs. 20.2 bench digest per cycle and per row.

- v0.48: section 20, I/O protocol inventory (chat APIs, modality APIs, tool and agent protocols, transports, model formats), each an adapter with a conformance bench row.

- v0.47: results publish per item as scored, running totals live, never held to cycle end; any MIME in, any MIME out via pinned pre and post processors; pipeline is the system under test; multimodal and audio rows open now; every stage hashed in the receipt.
- v0.46: whole bench index every cycle, install tiers (lm-eval, own repos, Docker agent suites) in parallel on all three Cherry boxes; missing harness = harness pending row; HoloIO only label for protocol rows.
- v0.45: measurement rules (end-to-end time to done, machine-hour cost never 0.0, same-seed rung comparison), generator check with step 10k stop, funded keys off servers.
- v0.44: Cherry boxes run HoloIO on spare capacity.
- v0.43: never parked.
v0.42: apples to apples: every row runs the exact harness, commit, prompts, shots, sampling and scorer behind its cited frontier number; unnamed harness = unmatched. v0.41: bench speedrun (harness on chi-1, HoloIO-1 first, HoloIO-2, then Qwen3.5-0.8B plus adapter); dated bench index; site rules moved to SITE.md. v0.40: never pay frontier API fees: frontier scores, cost, tokens and time to done only from published leaderboards, Epoch's hub and model cards, each cited; rows without a published frontier number are unmatched. v0.39: serve more, exact only: every served model replays byte-exact on the integer CPU reference kernel, HoloIO-2 first, then Qwen3.5-0.8B plus adapter; bench index widened to 17 capability rows (agentic code incl. Rails' Agents on Rails, HLE, ARC-AGI-2, long context, tool use, factuality, domain, multimodal, games); every row reports score, USD cost per item, tokens and time to done; index grows from Epoch's hub and HF; agent rows run per rung. v0.38: litmus is every good public benchmark of every capability, 24/7 in repeat on a Cherry box, published in real time; frontier scores cached per model date; training sets deduplicated against suite items. v0.37: elevator pitch (just use HoloIO); litmus: Arrow routes a would-be refusal; bases abliterated by default as a rank-1 adapter, reversing v0.36; Condor line says bet, not done; HoloIO-3 48.1M on RunPod, step 2500 under bar; specialist candidate vs listed; unpublished rung not a base. v0.36: Forever Magnet (IQ Labs) added to the section 17 comparison; uncensored and abliterated repos excluded as bases (19). v0.35: hypothesis stated in Goal; Condor figures corrected to AFRL's own slides. v0.34: Goal section at the top (frontier effectiveness, Condor pitch, frontier scoreboard, order of work); changelog moved here; specialist lane row updated. v0.33: pitch line in positioning (Condor Cluster analogy). v0.32: goal in 19: outpace frontier on effectiveness, scored per task family on public benchmarks against a named frontier model. v0.31: specialist fleets per base, bases picked from hfindex, one claim per base, family and seed (19); no duplicate training. v0.30: gate 7 pass (6 gates pass, all self-run). v0.29: GPU server trains only; cap is the smaller of half balance and balance minus 30 days of live servers; a rung that does not fit locally stops. v0.28: one GPU start rule; base excludes outside-party items; budget enforced by the provisioner with a live-server reserve; launch honesty rewritten; step 4 does not unlock audits. v0.27: Cherry GPU start condition and budget (19). v0.26: one current state everywhere (section 1, 11, 17, positioning, launch column agree with the live HoloIO-1 receipt); scoreboard cut to one hit; HoloIO-2 one number per seed; section 19 window and timeout fixes; qwencoin graph removed from 18. v0.25: section 19 model ladder, sequential; hourly Cherry GPU when a rung outgrows local machines. v0.24: section 17 today column updated to live gates; scoreboard of hits and misses. v0.23: no operator side, every role permissionless, two-witness RPC rule (15.6); node key read from its own Solana memo (15.1). v0.22: qwencoin graph cut; Solana is the only chain and its finality the only consensus; cairns are signed JSON on any transport (12). v0.15: coin named HOLOIO (not qwencoin); 18.7 x402 accepts[] rail priced dynamically below USDC, 18.8 further coin uses. v0.14: coin launches on pump.fun as the distribution rail; issuance reworked for fixed supply. v0.13: section 18, the coin (qwencoin canonical on Solana as the swarm's bond and work token). v0.12: one client hop (2.1 = §16 fix 1), one trace (Merkle root committed, CBOR leaves), conflict graph recomputable by f, paid challengers. v0.11: section 17 comparison vs Brok, weights.sol, Neuron Network. v0.10: section 16 complexity pass, with five scaling fixes. v0.9: section 2.9 tightened (beacon, stake sizing, inclusion and withholding, canonical trace encoding, verifier conflict graph, audit confidence); section 15 deployment checklist. v0.8: 2.9 bribe-resistant router. v0.7: internet routing (2), fitness (14). Paper results are as their authors report; swarm results are as the swarm reports; neither independently checked here.
