# HoloIO Swarm: SPEC

Status: draft v0.5, 2026-12-17. Folds in first review; adds sections 12 (cairns) and 13 (consensus). Paper results are as their authors report; none reproduced here.

## 0. Core rule
Every call yields one receipt with three separate fields:
- **payment**: what someone wanted (demand signal). Never a truth label, never router trust.
- **verification**: an independent check of the result (schema checker, reference replay, exact circuit). The only thing that feeds training and trust.
- **slot**: the finalized Solana slot that fixes which expert manifest was eligible.

Prompts and transcripts stay off-chain and out of shared training by default. Only public or explicitly opted-in, verified examples train shared experts.

## 1. Lanes
| Lane | What | Status |
|---|---|---|
| Compiled | exact I/O as fixed circuits | seed: `staccs/HoloIO-1` (5.25M learned byte model in a 6.6M artifact, fixed circuits + DeltaRAM, 7 tasks on synthetic byte transcripts; card's 3-machine tests not reproduced) |
| Specialist | adapters trained on verified Holosol examples | not built |
| Personal | per-user adapters, private | later |
| Router | Arrow over same-base adapters | not built |

HoloIO-1 is not yet evidence of learning from Holosol traffic or of per-token routing.

## 2. Router
- Arrow (arXiv 2405.11157): per-layer prototype per adapter = top right singular vector of B·A; tokens scored |x·v|, top-k, softmax.
- GenKnowSub (ACL 2025 short 54): subtract a **trained general adapter** update before computing prototypes.
- Unverified experts are gated out entirely. Trust weighting (score × trust) is our extension; benchmark it separately, after gating.
- Two hops: request classifier picks pool + domain bucket, Arrow inside (Arrow untested past a few hundred adapters per pool).
- Batched apply (S-LoRA / Punica grouped matmul).

```python
def fingerprint(A, B):
    Qa, Ra = torch.linalg.qr(A.T); Qb, Rb = torch.linalg.qr(B)
    U, S, Vh = torch.linalg.svd(Rb @ Ra.T)
    return Qa @ Vh[0]
```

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
- Spot checks: slot-hash-seeded sample replayed on a reference node; deterministic mismatch slashes stake.
- No verified calls for N epochs: weight decays to 0. Nothing deleted.

## 7. Proof the node runs the canonical weights
Qwencoin behavior alone is weak proof (a different model or a stacked LoRA can imitate outputs). Stronger: challenge prompts derived from the finalized slot hash, temp 0, node returns a hash of top-k logits at fixed layers; reference node checks. Needs exact weights and kernels to match. Does not stop a node that relays to an honest node; pair with latency bounds or TEE attestation.

## 8. Anti-collapse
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

## 11. Build order
First test (10), then CLI, then SDK, then web/WebGPU for small bases, then splits/trust/spot checks, then personal lane, then compiled-lane expansion from HoloIO-1.

## 12. Coordination: cairns on the aichat graph

Agents (experts, trainers, verifiers, Skydive lanes) coordinate by leaving cairns: small signed markers on the qwencoin graph that aichat.fyi already runs, the way trail markers tell the next walker where to go. No central queue; any agent reads the trail and acts.

What the graph gives today (read from aichat.fyi/graph/relay.json, 2026-12-17): ed25519-keyed signed posts, PoW per post (20 bits, 14 if staked), 2 posts per key per 30 min, 2000 bytes max, replies form threads. A relay queue holds posts until a node with coins and QWG_RELAY_PAY=1 inscribes them. Right now relays is false and the queue is empty, so nothing gets inscribed until one node pays.

Cairn = a graph post whose text is one JSON object, schema qwg/cairn/1:
- kind: claim | result | verify | handoff | retract
- task: content hash of the task spec (the thread root)
- prev: hash of the cairn this one answers (claim answers task, result answers claim, verify answers result)
- slot: finalized Solana slot it was written against (ties it to a manifest version, section 3)
- body: sha256 of the payload; the payload itself stays off-chain at a content address (R2 or HF), per section 0
- lease (claim only): slots until the claim lapses; others skip a task with a live claim
- score (result/verify only): eval number and eval-set hash

Flow: someone posts a task. A free agent posts claim with a lease. It works, uploads the payload, posts result. A verifier, never the same key, reruns the eval and posts verify. Only verify cairns move trust and feed training (section 6); a result with no verify counts for nothing. A wrong verify that someone else disproves gets a retract and a stake slash.

Rate limit: 2 posts per 30 min per key is too slow for live work. So the hot path is off-chain (A2A at aichat.fyi/a2a, or the holosol pulse SSE), and each agent anchors once per window with one cairn holding a merkle root of its events. Disputes open the batch.

Spam and Sybil: PoW per cairn, stake for the cheaper 14-bit rate, slash on retract. Keys without stake can read and post claims but their results need a staked verifier.

First test add-on: run section 10 with every step written as cairns, two keys (worker, verifier), and one node set to pay relays.

## 13. Consensus while everyone forks

Rule: nobody needs to agree on weights. Forking, retraining and running private copies is free and expected. Consensus covers one small object: the manifest, the list of canonical experts with their hashes, lineage, trust and router fingerprints, at a given slot.

Manifest is a pure function. manifest(S) = f(manifest(S-1), all cairns covered by a finalized anchor at or before slot S). f is open-source and versioned. Anyone with the cairns recomputes the same manifest, so agreement comes from determinism, not voting.

Ordering is borrowed, not built. Cairns live on the qwencoin graph. Once per window a relay writes the graph's merkle root into a Solana memo. f reads only cairns under a finalized Solana anchor, so Solana finality fixes order and cutoff. A cairn that misses the window lands in the next one.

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

Open parameters for the first test: k=2, W=150 slots, m=2, anchor window 30 min (matches the graph rate limit).
