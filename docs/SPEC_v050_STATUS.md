# SPEC.md v0.50 itemized status (honest audit)

Generated: 2026-12-17T10:06:49Z

- Total items: **258**
- Fully hit (pass): **92** (35.7%)
- Partial: **75**
- Miss: **91**
- Miss rate (partial + miss): **64.3%** (166/258)
- High-priority items: 28 pass / 29 partial / 27 miss
- Strict miss rate treats partial + miss as not hit. Evidence in `results/spec_v050_audit.json`.

## By section

| Section | Pass | Partial | Miss | Total |
|---|---:|---:|---:|---:|
| 0 | 3 | 0 | 0 | 3 |
| 1 | 5 | 2 | 3 | 10 |
| 10 | 9 | 0 | 0 | 9 |
| 10/12 | 0 | 1 | 0 | 1 |
| 11 | 7 | 0 | 1 | 8 |
| 12 | 3 | 2 | 4 | 9 |
| 13 | 3 | 5 | 0 | 8 |
| 14 | 4 | 2 | 0 | 6 |
| 15 | 4 | 2 | 1 | 7 |
| 16 | 5 | 0 | 2 | 7 |
| 17 | 3 | 0 | 0 | 3 |
| 18 | 1 | 2 | 10 | 13 |
| 19 | 3 | 11 | 8 | 22 |
| 2 | 13 | 8 | 5 | 26 |
| 20 | 10 | 25 | 49 | 84 |
| 3 | 9 | 2 | 1 | 12 |
| 4 | 1 | 0 | 2 | 3 |
| 5 | 1 | 0 | 0 | 1 |
| 6 | 3 | 2 | 0 | 5 |
| 7 | 0 | 1 | 0 | 1 |
| 8 | 1 | 1 | 0 | 2 |
| 9 | 3 | 0 | 0 | 3 |
| Goal | 1 | 9 | 5 | 15 |

## Items

| ID | Section | Status | Requirement | Evidence / gap |
|---|---|---|---|---|
| G01 | Goal | miss | Frontier scoreboard: per-task-family routed swarm vs named frontier model, same public items fresh seed same scorer, both published | No frontier families measured; live /holoio/v1/bench counts outside=0 / GAP: No frontier comparison run; scoreboard families passed = 0 |
| G02 | Goal | partial | Every good public benchmark capability row in bench index is run (whole index every cycle, not sample) | Live bench endpoint: index_suites=71, rows=71, counts={'harness_pending': 43, 'holoio_only': 11, 'not_matched': 17, 'outside': 0}, status=running / GAP: 43 rows harness_pending, 17 not_matched, 0 outside; only 19 suites done; only HoloIO-1 cycle |
| G03 | Goal | partial | Litmus: every public benchmark run 24/7 in repeat on a Cherry box, published in real time | Two bench runners active on chi-1 and lt-1 (runners=[{'box': 'chi-1', 'last_heartbeat_unix': 1797502005, 'last_item': 1797502005, 'restarted_unix': 1797482399}, {'box': 'lt-1', 'last_heartbeat_unix': 1797502005, 'last_item': 1797502005, 'restarted_unix': 1797482406}]); running cycle 20261217T040000Z / GAP: Single in-progress cycle, not repeat/full coverage; many harnesses pending |
| G04 | Goal | partial | Every row reports score, USD cost/item and per correct item, tokens in/out, time to done p50/p95 for both sides | Live bench rows include passed/items, usd_per_item, row_cost_usd, tokens_in/out, time_p50/p95; outside=0 / GAP: No outside-side numbers (outside=0); not all rows have items/timings |
| G05 | Goal | partial | Bench index is a dated file; each add/change/saturation is a new dated entry (cairn) checked against Epoch hub and HF | docs/bench_index.json exists (schema holoio/bench_index/1, updated 2026-12-17); hf_upload HoloIO-1/2 docs copies / GAP: Single initial entry; no dated per-change cairn log; no Epoch/HF discovery log |
| G06 | Goal | miss | Cadence: function-level/knowledge/math/reasoning/factuality/multilingual/commonsense every cycle; repo/agent rows per rung | Only partial lm-eval runner state (gpqa_diamond/mgsm/truthfulqa running; ifeval/math_500 pending); no full cadence cycle / GAP: No complete multi-capability cycle |
| G07 | Goal | partial | Cost rules: HoloIO cost includes machine hours at billed price + x402; frontier only published numbers; list price only with published token count | Bench rows carry usd_per_item/row_cost_usd/time_basis; scripts/bench* measure caller end-to-end; frontier side empty / GAP: No outside/frontier cost cells; x402 cost only on holosol RPC, not holoio bench |
| G08 | Goal | pass | Swarm never pays frontier API fees; frontier side from published leaderboards/model cards only | bench scripts call only local rpc.holosol.xyz/holoio/v1/run and published bench_index; no frontier API keys in bench scripts |
| G09 | Goal | miss | Every frontier cell cites source URL, date and harness settings; no published frontier score => listed unmatched not scored | Live bench rows have no source_url/source_date fields; outside=0; not_matched rows have no cited source / GAP: Source/date/harness citation fields missing; 0 outside rows |
| G10 | Goal | miss | Apples-to-apples: each row runs exact official harness at cited commit/prompts/shots/sampling/scorer; unnamed harness = unmatched | 43 rows harness_pending; only HoloIO protocol exact-eval and partial lm-eval; no official frontier harness commits configured per row / GAP: Official harnesses not installed/run for most suites |
| G11 | Goal | partial | Every item result is a signed cairn and cycle totals stream to public /holoio/v1/bench and HF dataset as they finish | Live /holoio/v1/bench 200 with running status/items_scored=27893; bench cycle has item_cairns_root_all; HF dataset staccs/holoio-cairns exists / GAP: Per-item signed cairn streaming coverage not verified for every item; endpoint not full SSE |
| G12 | Goal | partial | Contamination: training sets deduplicated vs every suite item (13-gram overlap) and overlap count published beside rung | swarm/contamination.py + tests/test_contamination.py; eval filter checks mask template positions; HoloIO-3 v4 filter check exists / GAP: Live bench rows all overlap_13gram=None (overlap unchecked); not published beside rungs |
| G13 | Goal | partial | Refusal routing row: abliteration rank-1 adapter routed where stock base refuses, answer non-refusal, receipt names adapter; XSTest/OR-Bench | Abliteration adapter artifacts/eval files exist (results/abliteration_eval.json, abliteration_v2_rejected.json, abliteration_v3_lm_eval.json); spec text says Not yet run / GAP: No routed refusal pass on XSTest/OR-Bench with receipt naming adapter |
| G14 | Goal | miss | Ladder order: next rung starts only after current published; nothing skipped; two rungs never train at once | RunPod H5/H6/H7 concurrent training/unfinished per session state; historical parallel rungs / GAP: Multiple rungs training concurrently and H5/H6/H7 unpublished |
| G15 | Goal | partial | Every answer replayable byte-exact (serve more, exact only) | HoloIO-1 replay exact cross-machine (e3/e2e, 320/320 mac1, 600/600 AMD, 320/320 mac2 counting retry); live /holoio/v1/run Ed25519 / GAP: HoloIO-2/3/4 not byte-exact served; Qwen specialists via aichat not exact-kernel replay |
| Z01 | 0 | pass | Receipt has three separate fields: payment (demand only), verification (only trust/training input), slot (manifest eligibility) | swarm/receipt.py + tests/test_swarm_receipt.py; live hr1 receipts include payment null, verification unverified, finalized slot |
| Z02 | 0 | pass | Payment never a truth label/router trust; prompts/transcripts off-chain by default; only public/opted-in verified examples train shared experts | tests/test_swarm_receipt.py + first_test paid-but-wrong rejection; ingest opt-in/verify tests |
| Z03 | 0 | pass | Canonical receipt encoding, Ed25519 envelope, replay idempotent, error calls get no receipt, unknown field versions fail closed | swarm/receipt.py + real_receipt.py + tests; live error receipt probe in results/rebuild_gates.json |
| L01 | 1 | pass | Compiled lane: HoloIO-1 exact codec <=64 B, cross-machine exact stress evidence | results/e2e + HoloIO-1 card; 320/320 mac1, 600/600 AMD Vulkan, 320/320 mac2 (one UDP timeout retry matched) |
| L02 | 1 | pass | HoloIO-2 documented honestly as not exact: 394/436 = 90.37% on fresh seed 7007; weak ctx/dns_q named | results/eval_holoio2_seed7007.json, eval_holoio2_seed3003.json; HF card |
| L03 | 1 | miss | Specialist lane: fleets trained per base on verified Holosol traffic (not just synthetic/public) | 30 live specialists in registry (15 Qwen3.5-0.8B + 15 Qwen4-35B-A3B LoRA); none trained on verified Holosol traffic / GAP: No fleet trained on verified Holosol capture slices |
| L04 | 1 | miss | Personal lane: per-user adapters, private domain user:<pubkey> | Not built (no personal lane runtime) / GAP: Entire lens missing |
| L05 | 1 | pass | Router local: Arrow + GenKnowSub implementation with tests | swarm/router.py, tests/test_swarm_router.py, spec_v8_conformance 48/48 local clauses |
| L06 | 1 | partial | WAN router 2.1-2.8 implemented on live nodes | swarm/router_wan.py + tests/test_router_wan.py local implementation/trace tests / GAP: Not deployed as live routing across nodes; local/sim only |
| L07 | 1 | partial | Router 2.9 decentralized bribe-resistant routing implemented live | Local conformance/sim: spec_v8_conformance 2.9.* pass; bribe_v09 tests; live spotcheck audits first-party only / GAP: No staked VRF-assigned verifier network live; slash/bond not exercised on-chain |
| L08 | 1 | pass | HoloIO-1 endpoint rpc.holosol.xyz/holoio/v1/run returns Ed25519 hr1 receipt replayable, key pinned by Solana memo | results/deployment_checklist.json item1; results/rebuild_gates.json gate1; live endpoint probe |
| L09 | 1 | pass | rpc.holosol.xyz/v1/models lists holoio-1 slot-pinned to signed hash list, canonical false | results/live_manifest_gating.json all_checks_true; HfIndex manifest pin |
| L10 | 1 | miss | Every served answer receipt is stranger-verifiable hr1 Ed25519 (aichat.fyi and other holo-gw paths except HoloIO-1) | aichat.fyi emits HMAC X-Holo-Receipt keyed by aichat-edge; only signer can check; treated as no receipt per spec §1 / GAP: aichat and other paths not hr1 Ed25519 stranger-replayable |
| R01 | 2.1 | pass | Client global hop: pure function of manifest(slot), layer-0 pooled prototypes, family centroids O(sqrt(E)d), coverage score minus lambda*RTT | tests/test_router_wan.py; spec_v8_conformance 2.1.a/b; complexity_bench global_hop_* checks / GAP: Local implementation; not live WAN |
| R02 | 2.1 | pass | Local hop: per-token per-layer Arrow over resident experts, fixed point int16 scores, ties expert hash, hysteresis epsilon | spec_v8_conformance 2.1.c; swarm/router_wan.py fixed-point trace |
| R03 | 2.1 | pass | Migration: handoff at chunk boundary to better node by margin mu, one re-prefill same base, no KV transfer | swarm/router_wan.py migration_mu_i16/migrated trace; test_router_wan |
| R04 | 2.1 | pass | Pool hop: first hop chooses base-model pool, then global/local expert hop | swarm/router.py two-hop classifier/GenKnowSub; tests/test_swarm_router.py |
| R05 | 2.2 | pass | Manifest lag: route is pure fn of slot/prompt/prototypes(slot); accept slots within R anchor windows, refuse older; in-flight pinned | results/live_manifest_gating.json (slot_query_exact accepted, stale 409); tests/test_router_wan.py in-flight pinning |
| R06 | 2.3 | pass | Replayable routing: trace committed as Merkle root in receipt, deterministic CBOR leaves, auditor opens sampled leaves/recomputes | swarm/router_wan.py router_trace_hash; spec_v8_conformance 2.9.2; tests/test_router_wan.py |
| R07 | 2.4 | partial | Sampling seed = H(slot_hash // request_id); output reproducible from receipt | Slot-pinned receipts and router conformance present; result field contract not evidenced end-to-end in live receipts / GAP: No live sampler seed field verified |
| R08 | 2.5 | partial | Availability-aware routing: mask no-live-replica experts, hedge after timeout tau, top-k fallthrough, prototypes by expert hash not node | Local router_wan has availability proto/hedge fields; tests/test_router_wan.py / GAP: Not exercised with live node churn |
| R09 | 2.6 | partial | Adversarial entropy: prototype normalization, GenKnowSub subtraction, per-expert routing-share cap s_max per window, trust gate, trace-hash spot check | Router gating/GenKnowSub/trace check tests exist; no s_max cap found in swarm code / GAP: Per-window per-expert share cap s_max=25% missing |
| R10 | 2.7 | pass | Retrain drift: prototypes keyed by expert hash; retrain is new hash so stale prototypes never route new weights | swarm/hfindex_intake.py + tests/test_hfindex_intake.py reject base mismatch; prototype keyed by adapter hash |
| R11 | 2.8 | pass | Scale: cluster prototypes into families coarse-to-fine; complexity benchmarks at E=10/100/1000 show sqrt(E) scaling | results/complexity_bench.json 46/46 checks true (global hop E10/E100/E1000 centroid bytes/latency) |
| R12 | 2.9.1 | pass | Client SDK computes global hop and signs it into request; node has no discretion over eligible experts | spec_v8_conformance 2.9.1a-c true; swarm/global_hop_trace.py + router_wan tests / GAP: Local conformance; not live SDK/node |
| R13 | 2.9.2 | pass | Commit before audit: receipt carries trace Merkle root; receipts batched into next cairn merkle root with inclusion proof | spec_v8_conformance 2.9.2a-c true; results/any_transport_cairns.json manifests; swarm/global_hop_trace.py |
| R14 | 2.9.3 | partial | Random prover chosen after finalized anchor via VRF selects receipts at p_audit and staked verifier never owner/worker | spec_v8_conformance 2.9.3a-d true (local/sim); live_spotcheck_audits used post-receipt finalized blockhash seed, first-party auditor only / GAP: No staked verifier assignment/VRF committee live; first-party auditor only |
| R15 | 2.9.4 | partial | Slash sized to bribe: node stake >= kickback_cap/p_audit with margin; failed replay slashes node/trust; covering verifier slashed | spec_v8_conformance 2.9.4a-d true (sim); tests/test_bribe_v09.py / GAP: No live bonded stake/slash on Solana |
| R16 | 2.9.5 | partial | Open challenge: any key replays anchored receipt within W, posts retract with mismatching leaf; upheld challenger gets beta=50% slash, rest burns | spec_v8_conformance 2.9.5a-b true (sim); tests/test_swarm_cairn.py; no live challenge endpoint with bonded bounty / GAP: Simulation only; no live challenge/slash endpoint/bond |
| R17 | 2.9.6 | pass | No-ZK rationale: replayable fixed-point traces + random audits instead of per-token SNARK | SPEC §2.9.6; spec_v8_conformance 2.9.6 |
| R18 | 2.9.7 | miss | Beacon: audit seed = H(finalized slot hash anchor_slot+D), D=32, staked committee VRF threshold 3/5; stall fallback doubles p_audit | No beacon/committee/D=32 implementation found in swarm/ / GAP: Committee VRF and fallback not implemented; live audits use blockhash only |
| R19 | 2.9.8 | miss | Stake sizing live: fee_ref 7-day median, kickback_cap=50*fee_ref, stake valued at 7-day TWAP, refusals if below floor | No on-chain HOLOIO/USDC pool or 7-day TWAP; coin not launched; local coin/x402 modules are simulation only / GAP: Requires live coin/TWAP/stake |
| R20 | 2.9.9 | miss | Stake withdrawal lockup cooldown >= W + 2D + one anchor window | No live staking program/cooldown code / GAP: Not implemented live |
| R21 | 2.9.10 | miss | Inclusion/withholding: receipt valid only if hash appears in anchored cairn batch within one anchor window; withholding slashes node | Live /holoio/v1/cairns requires manual post + anchor; no automatic receipt-in-window inclusion check or withholding slash / GAP: Not implemented |
| R22 | 2.9.11 | pass | Canonical trace encoding deterministic CBOR fields; trace_hash=sha256; reference-kernel replay mismatch rule | swarm/router_wan.py/router_trace_hash; spec_v8_conformance; tests/test_router_wan.py |
| R23 | 2.9.12 | partial | Verifier conflict graph recomputable from owner registration, co-signers, stake funding source; distance>=2; stake-weighted sampling | Local conformance/sim tests cover conflict rules; no live key registration/stake funding graph / GAP: Not live; implementation only in conformance tests |
| R24 | 2.9.13 | pass | Audit confidence: 1-(1-c*p_audit)^N reported over >=100 seeds; honest node disputes/tolerance noise zero slashes | spec_v8_conformance 10.8.* + results/bribe_sim.json; first_test_v07 checks / GAP: Offline simulation only |
| R25 | 2.9 | partial | Open router params C=64, lambda for 100ms=one decile, mu=epsilon=0.02, R=5 windows, tau=2x p50, s_max=25% | Constants for C/lambda/mu/epsilon/R/tau present in tests/router_wan; s_max cap missing / GAP: s_max not implemented |
| R26 | 2.9 | miss | 2.9 router deployed in production serving path with live traces | Live serving /holoio/v1/run is unrouted HoloIO-1 only; aichat uses Ridge/GenKnowSub Arrow over specialists with no trace merkle receipt / GAP: Live production routing does not carry 2.9 traces/audits |
| I01 | 3 | pass | Inputs accepted: jsonl, verified capture slice opt-in signed, LoRA on pool base, full fine-tune diff; reject quants/base mismatch | swarm/ingest.py + tests/test_swarm_ingest.py; hfindex intake rejects quantized GGUF and base mismatch |
| I02 | 3.1 | partial | validate stage: schema, base_hash, dedupe, PII strip, opt-in flag | ingest validate handles schema/base/opt-in/dedupe per tests; no explicit PII strip implementation found in swarm/ingest.py / GAP: PII strip missing/unevidenced |
| I03 | 3.2 | pass | verify stage: drop examples without passing verification; paid-but-wrong never passes | first_test_v07 check4 paid_but_wrong_never_trains_or_trust true; tests/test_spec_first_test.py |
| I04 | 3.3 | pass | train stage: weighted SFT on checked examples, LoRA default, HERA only as A/B arm | holo expert add --arm {lora,hera}; tests/test_lora_experts.py/test_swarm_ingest.py |
| I05 | 3.4 | pass | eval stage: held-out later slots + pool canaries; drift <2% on existing experts | swarm/ingest.py canary/drift gate; CLI prints canary drift <2%; tests/test_swarm_ingest.py |
| I06 | 3.5 | pass | fingerprint stage: GenKnowSub + Arrow prototypes | swarm/router.py + ingest.py fingerprint tests; spec_v8_conformance |
| I07 | 3.6 | pass | manifest stage: signed {adapter_hash, base_hash, parent, owner, domain, eval_report}; promoted at finalized slot | swarm/ingest.py + tests/test_swarm_ingest.py; mock finalized slot promotion in first_test_v07 check5 |
| I08 | 3.7 | pass | serve stage: in-flight requests finish on manifest they started on | first_test_v07 check5 inflight stays old manifest; tests |
| I09 | 3 | pass | CLI doors: holo expert add ./data.jsonl --base <hash> --domain <id>; holo expert status/pull <id> | CLI help shows expert add/status/pull/list/promote; tests/test_swarm_ingest.py |
| I10 | 3 | partial | SDK doors: TS and Python same verbs, job handle with stage events | Python SDK swarm/sdk.py exposes expert helpers/tests/test_swarm_sdk.py; no TS SDK found outside site / GAP: TypeScript SDK missing |
| I11 | 3 | miss | Web + WebGPU door: drop a file, train small bases in browser (GaNsZO), wallet-signed manifest | site Specialize page explicitly says 'The browser form does not train'; no WebGPU/GaNsZO training / GAP: Browser/WebGPU training not built |
| I12 | 3 | pass | Browser training speed reported as unmeasured, not claimed | site Specialize page says browser form does not train; docs no speed claim |
| PL1 | 4 | miss | Personal lane: same pipeline private domain user:<pubkey> | No personal-lane runtime/domain enforcement / GAP: Not built |
| PL2 | 4 | miss | Personal memory can follow SpillKV bounds (GPU cache only, notes limitations) | No per-user memory/SpillKV implementation / GAP: Not built |
| PL3 | 4 | pass | Unsloth GGUF offload separate path; not claimed to stack with GaNsZO on 8GB | No false claim found; docs/site state local MLX/LoRA path only |
| CS1 | 5 | pass | Exact compiled skills in gated heads; count exact only with proof or exhaustive check (HoloIO-1 first artifact) | HoloIO-1 exact codec/circuit exhaustive tests and cross-machine stress (results/e2e, card) / GAP: No standardized reusable exactness certificate format yet |
| PT1 | 6 | partial | x402 via PayAI; split by routed weight; royalties up lineage live | x402 v2 live on holosol for USDC RPC; swarm/payment_plans.py/payments.py/x402_holoio.py local tests; PayAI arbitrary SPL/HOLOIO unconfirmed; 0 outside x402 buyers / GAP: HoloIO x402 rail and split/royalties not live with outside payers |
| PT2 | 6 | pass | Trust = EMA of verified-correct results, never dollars | swarm/receipt.py trust EMA/decay + tests/test_swarm_receipt.py; paid-wrong rejected |
| PT3 | 6 | partial | Spot checks: VRF-selected sample replayed by VRF-assigned staked verifier; mismatch slashes | results/live_spotcheck_audits.json: 2/2 live audits passed at p_audit=0.10 high-value, 4 gateway receipts 0 audited at 0.01, first-party auditor only; no staked outside verifier / GAP: No VRF-assigned staked outside verifier; no live slash |
| PT4 | 6 | pass | No verified calls for N epochs: weight decays to 0; nothing deleted | swarm/fitness.py trust decay + tests/test_swarm_fitness.py |
| PT5 | 6 | pass | Fitness and selection per section 14 | swarm/fitness.py + results/fitness_sim.json + tests / GAP: Simulation/local only |
| CW1 | 7 | partial | Proof node runs canonical weights: slot-hash-derived challenge prompts temp 0 + hash of top-k logits at fixed layers, reference node checks | swarm/scale_ckpt_challenge.py + tests/test_scale_ckpt_challenge.py local implementation / GAP: Not live against serving nodes; no live logit-hash challenge endpoint |
| AC1 | 8 | pass | Verified means assigned verifier (not owner, graph distance >=2); until then nothing retrains and no trust moves; operator checks never count | swarm/diversity.py + anti-collapse gate tests; marketing/docs state no retrain until assigned verifier |
| AC2 | 8 | partial | Train on outside evidence only; track per-pool semantic diversity vs held-out external sets; market traffic not assumed to fix | swarm/diversity.py + tests/test_swarm_diversity.py; no live per-pool diversity tracking in production registry / GAP: Live monitoring missing |
| NC1 | 9 | pass | Do not claim cross-base transfer moves LoRA weights; research only (16-25% recall) | Docs/site no such claim; results/marketing_claims.json all_checks_true |
| NC2 | 9 | pass | Do not claim hallucination theorem makes swarm an oracle | Docs/site no such claim; marketing guard clean |
| NC3 | 9 | pass | Respect Lim-PO SFT reduction scope (constrained recommenders only) | Docs no overclaim; marketing guard clean |
| FT1 | 10.1 | pass | One read-only Holosol lane, exact schema checker, two same-base adapters | first_test_v07 checks: {'14_rho10_delta1_parasite_fork_no_routing_gain': True, '1_one_readonly_lane_exact_schema_checker_two_same_base_adapters': True, '2_replay_permissioned_verified_slot_order': True, '3_base_vs_arrow_vs_arrow_genknowsub_heldout': True, '4_paid_but_wrong_never_trains_or_trust': True, '5_manifest_promotion_inflight_old_slot': True, '6_two_nodes_same_slot_1000_requests_zero_mismatch': True, '7_throughput_score_10_100_1000_experts': True} |
| FT2 | 10.2 | pass | Replay permissioned verified examples in slot order | first_test_v07 checks true; tests/test_spec_first_test.py |
| FT3 | 10.3 | pass | Compare base vs Arrow vs Arrow+GenKnowSub on later held-out slots | first_test_v07 checks true; spec_v8_conformance |
| FT4 | 10.4 | pass | Inject paid-but-wrong receipt; prove it never enters training or raises trust | first_test_v07 check4 true |
| FT5 | 10.5 | pass | Promote signed manifest at mock finalized slot; in-flight request stays on old manifest | first_test_v07 check5 true |
| FT6 | 10.6 | pass | Routing disagreement rate: two clients/two nodes same slot 1,000 requests 0 mismatches in hops and trace roots | first_test_v07 check6 true; tests/test_router_wan.py / GAP: Offline simulation |
| FT7 | 10.7 | pass | Throughput/score at 10, 100, 1,000 experts; global-hop latency/centroid bytes; per-token vs per-chunk; rank-1 vs GenKnowSub | first_test_v07 check7 + results/complexity_bench.json 46/46 / GAP: Offline measurement |
| FT8 | 10.8 | pass | Bribed node routes 5% off-trace; VRF audits catch within expected count and slash; honest node never slashed | first_test_v07 checks + spec_v8_conformance 10.8.1-5 true; results/bribe_sim.json / GAP: Offline simulation only |
| FT9 | 10 | pass | First test add-on: rho=10%, delta=1 eval point, deliberate parasite fork gains no routing share | first_test_v07 check 14_rho10_delta1_parasite_fork_no_routing_gain true; results/fitness_sim.json |
| FT10 | 10/12 | partial | First test add-on: every section 10 step written as cairns over holo-gw + second transport, two staked keys, two anchorers, f same manifest | results/any_transport_cairns.json (holo-gw + HF dataset, 2 anchorers, same manifest true) covers claim/result/verify cairns; not every section 10 step; keys unstaked / GAP: Not full section 10 as cairns; no staked keys |
| B01 | 11 | pass | Gate 1: replayable receipt (HoloIO-1 Ed25519 endpoint only) | results/rebuild_gates.json gate1 true; deployment_checklist item1 / GAP: Self-run |
| B02 | 11 | pass | Gate 2: cairns on any transport (holo-gw + HF dataset, two anchorers, same manifest) | results/any_transport_cairns.json all checks true; interwire 4 transports / GAP: Self-run |
| B03 | 11 | pass | Gate 3: anchor on Solana memo | results/any_transport_cairns.json anchors; live Solana memo tx verified / GAP: Self-run |
| B04 | 11 | pass | Gate 4: FTL simulate-as-verify simulation pass | results/ftl_verify_sim.json / rebuild_gates; simulation explicitly not unlock audits |
| B05 | 11 | pass | Gate 5: slot-pinned /v1/models against signed hash list | results/live_manifest_gating.json all_checks_true / GAP: Not canonical manifest |
| B06 | 11 | pass | Gate 7: hfindex intake accepts 2 local LoRA adapters with signed claim cairns; rejects quantized GGUF/base mismatch; nothing activated/verified | results/hfindex_sim.json tests/test_hfindex_intake.py; gate7 pass / GAP: Self-run |
| B07 | 11 | miss | Every gate pass checked by an outside verifier (not Stacc keys) | All gates and live audits self-run first-party only; canonical=false everywhere / GAP: Blocked on outside third-party key/verifier |
| B08 | 11 | pass | Offline simulations never count toward REBUILD gates or §15 live checklist | results/rebuild_gates.json notes offline v0.7/v0.8 sims do not count; results/deployment_checklist.json item4 true |
| CA1 | 12 | pass | Solana is only chain and only consensus; no second chain/graph/mining | Repo/docs and code use Solana only; no other chain code |
| CA2 | 12 | pass | Cairn schema holo/cairn/1 canonical JSON signed Ed25519 with kind/task/prev/slot/body/lease/score/key/sig max 2000 bytes | swarm/holo_cairn.py + tests/test_holo_cairn.py; any_transport_cairns verifies holo/cairn/1 and <=2000 bytes |
| CA3 | 12 | miss | Cairn transport neutral and Sybil resistance HOLOIO stake only; no proof-of-work/no mining | Live /holoio/v1/cairns uses qwg/cairn/1 with PoW bits=8 required; stake not implemented / GAP: Live registry still requires PoW and uses legacy qwg schema |
| CA4 | 12 | pass | Anchoring: per-window Merkle root sorted hashes in Solana memo + leaf list at content address; plural anchorers union dedup; unanchored doesn't exist | results/any_transport_cairns.json 2 anchorers roots/leaves/txs; live /holoio/v1/cairns/anchor root; Solana memos confirmed / GAP: Permissionless plural anchorers exist but only Stacc keys active |
| CA5 | 12 | partial | Flow: task -> claim lease -> result -> verifier f-assigned (not worker/owner) verify; only verify moves trust/training; retract slash | Live cairn API derives verified_unconfirmed when distinct verifier posts; no f-assigned staked verifier or trust/training movement / GAP: Live flow doesn't assign verifier or move trust |
| CA6 | 12 | miss | Transport specialist role (latency/censorship/cost/reach/anchorer choice; scored by anchor rate/time; not canonical) | No transport specialist built / GAP: Role missing |
| CA7 | 12 | miss | Leanify specialist (Lean 4 kernel verify cairns; Leanify-1 459 proofs seed) | No Lean4 kernel verify integration / GAP: Role missing |
| CA8 | 12 | miss | Nash specialist: mechanism changes ship only with Nash cairn verified by assigned verifier | No Nash specialist/f-change gating / GAP: Role missing |
| CA9 | 12 | partial | First test add-on: run section 10 with every step as cairns, two staked keys, two transports, two anchorers, f same manifest | any_transport_cairns covers cairn subset on 2 transports/2 anchorers same manifest; section 10 not fully cairnized; keys unstaked / GAP: Partial coverage |
| CN1 | 13 | pass | Manifest is pure function f(manifest(S-1), anchored cairns <= S), open-source, versioned, anyone recomputes same result | swarm/consensus.py + tests/test_swarm_consensus.py; any_transport_cairns manifests equal from both anchorers/union |
| CN2 | 13 | pass | Ordering from finalized Solana anchor memos only; cutoff window; missed cairn lands next window | swarm/anchor_clock.py + consensus tests; live Solana memos finalized / GAP: Live permissionless anchorers not diverse yet |
| CN3 | 13 | partial | Canonical expert requires result + k distinct staked verify cairns (not worker), median score over domain bar, W slots no upheld retract, m availability attestations, no general-set regression | Local consensus/first_test simulations implement k=2/W=150/m=2; no live staked verifier/availability attestation or general-set gate in production manifest / GAP: Live canonical expert path not operating; canonical false |
| CN4 | 13 | partial | Fork kinds: new adapter parent pointer; new base new pool; private fork never enters manifest; rule fork f version at slot with receipts naming f/slot | Local consensus/fork tests exist; live receipts carry f/slot for HoloIO-1 but no manifest/trace; no live rule fork / GAP: Partial live receipt fields |
| CN5 | 13 | partial | Nondeterminism: verifiers report score with eval-set hash + tolerance band, f takes median of k; logit challenge on pinned reference kernel | Local conformance tests; no live reference-kernel challenge/median k verifiers / GAP: Live verifier median/reference-kernel challenge not operating |
| CN6 | 13 | partial | Disputes: anyone reruns inside W and posts retract; k other staked verifiers side -> slash bad verifiers, expert drops next manifest; after W final | Local cash/bribe/retract tests; no live challenge endpoint with staked slashes / GAP: Simulation only |
| CN7 | 13 | partial | Serving honestly: every request/receipt names manifest slot + f version; mismatched weights fail §7 challenge/lose trust; user can pin older slot | live_manifest_gating proves slot-pinned /v1/models and stale 409; HoloIO-1 receipt has slot/f; live request receipts do not include manifest/trace; no live challenge / GAP: Receipt lacks manifest/trace on live routed calls; challenge not live |
| CN8 | 13 | pass | Open params for first test: k=2, W=150 slots, m=2, anchor window 1 min (~150 slots) | swarm/consensus.py constants + tests; any_transport_cairns anchor_window_slots=150 |
| F01 | 14 | pass | fitness(e, window) = verified_quality(e) * demand_share(e); verified_quality zero => unroutable regardless of pay | swarm/fitness.py + tests/test_swarm_fitness.py; results/fitness_sim.json |
| F02 | 14 | pass | Darwinian mapping: organism expert hash, reproduction fork/retrain parent, inheritance royalties, selection routing share, death decay to 0 revivable, niche domain/pool | swarm/fitness.py + tests/test_swarm_fitness.py; inheritance/decay covered / GAP: Local simulation |
| F03 | 14 | partial | Failure fixes: exploration budget rho UCB; parasite fork margin delta; Goodhart rotating eval/slash; collusion k distinct seeded; Sybil HOLOIO stake; monoculture diversity; commons no regression | rho/delta/diversity/slash simulated and tested; live HOLOIO stake/collusion rings/rotating live eval sets not operating / GAP: Live Sybil/collusion/stake/eval rotation missing |
| F04 | 14 | partial | Governance is exit (new f version nodes adopt/ignore); users pin slot + f version they trust | Versioned consensus + slot pin tests; no live multiple f versions/adoption / GAP: Partial local support |
| F05 | 14 | pass | No claim market selection converges to truth; domains with no mechanical verifier stay out of shared lane | Docs/spec/marketing claims guard clean; no such overclaim |
| F06 | 14 | pass | First test add-on: run section 10 with rho=10%, delta=1, deliberate parasite fork gains no routing share over parent | first_test_v07 check 14_rho10_delta1_parasite_fork_no_routing_gain true; results/fitness_sim.json / GAP: Offline simulation |
| D01 | 15.1 | pass | Live item 1: HoloIO-1 holo-gw endpoint signed X-Holo-Receipt replayable by stranger (model/input/output/body hashes, slot, signature, reference kernel); key pinned Solana memo read via 2 RPC witnesses | results/deployment_checklist.json item_1_live_headers true; rebuild_gates gate1 true; results/live_manifest_gating.json Solana pin checks true / GAP: Key witnesses/self-run caveat: both key read paths are Stacc-operated infrastructure |
| D02 | 15.2 | pass | Live item 2: receipts appear in an anchored cairn batch within one window | results/deployment_checklist.json item2 anchored_batch true; results/live_anchored_cairn_batch.json |
| D03 | 15.3 | pass | Live item 3: spot-check audits fire at configured p_audit on live receipts | results/live_spotcheck_audits.json all_audits_passed true (2 high-value receipts audited p_audit=0.10 pass; 4 gateway receipts p_audit=0.01 0 audited); first-party auditor only / GAP: First-party auditor; outside verifier remains missing |
| D04 | 15.4 | pass | Live item 4: offline simulations never count toward live checklist | results/deployment_checklist.json item_4_offline_sims_excluded true |
| D05 | 15.5 | partial | Live item 5: HF cards and GitHub repo pushed after every gate change so public record matches gate file | results/deployment_checklist.json item_5 true and results/hf_cards_published.json; but recent runtime/gate-relevant changes (Cairn run API, worker patch) not mirrored to HF cards / GAP: Not updated after latest gate-relevant changes |
| D06 | 15.6 | partial | No operator side: every role (gateway, anchorer, cairn relay, vault crank, verifier, auditor) permissionless; two RPC witnesses not both party; day-one only Stacc keys is fact not role | Permissions: registry accepts any signed cairn, any anchorer; day one only Stacc keys active; live audits first-party auditor; no vault crank/outside verifier / GAP: All live roles effectively Stacc-operated; no outside verifier |
| D07 | 15.1 | miss | Routed call receipt (after 2.9 ships) adds manifest, f version, seed and trace root | HoloIO-1 live receipt has model/input/output/body/slot/f but no manifest/seed/trace_root; aichat receipts HMAC no trace / GAP: Routed receipt fields missing live |
| X01 | 16 | pass | Complexity pass table and five scaling fixes documented with costs | SPEC.md §16 table; results/complexity_bench.json 46/46 |
| X02 | 16.1 | pass | Fix 1: global hop uses pooled layer-0 embeddings/family centroids O(sqrt(E)d), clients don't run base model/hold all prototypes | swarm/global_hop_trace.py + results/complexity_bench.json E10/100/1000 centroid bytes sqrt scaling |
| X03 | 16.2 | pass | Fix 2: per-token trace Merkle root O(1) in receipt, audit opens O(log(T*L)) paths; T=1024 | swarm/router_wan.py/router_trace_hash + tests; complexity_bench trace checks |
| X04 | 16.3 | pass | Fix 3: intake drift check ANN prototype index + fixed random sample O(E log E) | swarm/global_hop_trace.py ANN index/fast drift + tests/test_complexity_bench.py |
| X05 | 16.4 | miss | Fix 4: manifest checkpoint every M windows; new node starts latest finalized checkpoint and replays O(M*K) | No manifest checkpoint hash anchoring/fast sync in swarm/consensus.py / GAP: Not implemented |
| X06 | 16.5 | miss | Fix 5: VRF-sample weight logit challenges at rate q per replica/window; O(E*m/H) load | swarm/scale_ckpt_challenge.py has local challenge logic but no VRF-sampled q-rate scheduling / GAP: VRF challenge scheduling missing |
| X07 | 16 | pass | First test add-on: measure local Arrow overhead A=10/100/1000 and trace Merkle build time T=1024 against table | results/complexity_bench.json local_arrow_A10/A100/A1000 checks and global_hop checks true |
| H01 | 17 | pass | Comparison table claims accurate; only hit row is HoloIO-1 answer tied to model; misses listed (execution checked, model size, crowd) | results/marketing_claims.json all_checks_true; verify_marketing_claims.py / GAP: Some today-column values superseded by newer work (specialists live); needs refresh |
| H02 | 17 | pass | Honest metric: outside verified paid calls (0) and no 'beats frontier' without named family/model/date | results/marketing_claims.json clean; live bench outside=0/not_a_win true; site rule enforced |
| H03 | 17 | pass | Launch-day honesty: no operator role but Stacc runs only servers/keys; docs say launch post states exactly that | SPEC §17 launch-day honesty + docs; state matches live deployment |
| K01 | 18 | miss | Serve: node must bond HOLOIO coin to be routable (stake floor), no bond no traffic live | No live HOLOIO token/staking program; coin not minted / GAP: Coin/staking not launched |
| K02 | 18 | miss | Verify: verifiers bond coin to be VRF-assigned audits live | No staked verifier program / GAP: Not launched |
| K03 | 18 | miss | Challenge: challenge posts bond returned+bounty beta if upheld, burned if frivolous live | Local challenge simulation only / GAP: Not launched |
| K04 | 18 | miss | Cairn tier: staked keys get swarm rate limits; anonymous public limits live | No stake tier in live registry / GAP: Not launched |
| K05 | 18 | miss | Slash and burn: every slash burns (1-beta) of bond | Local tests only; no on-chain program / GAP: Not launched |
| K06 | 18 | miss | Coin never required to buy a call; phi=20% of USDC fees pays bonded verified work | Design/local coin_spec only; no live coin or fee vault / GAP: Not launched |
| K07 | 18 | miss | pump.fun launch: fixed 1B supply mint/freeze revoked, zero dev buy, vault PDA creator fees/crank, buys <=1% pool depth, cold-start USDC escrow | Coin not minted/launched / GAP: Launch not done |
| K08 | 18 | miss | Security: per-domain p = kickback_cap / bond_value (7-day TWAP), clamped [1%,10%], warm-up no listing, no spot fallback | No live TWAP/pool; local math only / GAP: Not launched |
| K09 | 18 | miss | Launch order: devnet first test (bond/slash/burn/bounty/vault), gate1 live, then pump.fun launch | Not run; no devnet mint / GAP: Not done |
| K10 | 18 | miss | Publish bonded supply, verified calls per window, outside payers beside price | 0 outside payers tracked; no coin metrics / GAP: No coin metrics |
| K11 | 18.7 | partial | x402 HOLOIO accepts[]: price_usd*(1-d)/TWAP, d default 20% clamped [0,40%], manipulation guard 1h spot vs 7d TWAP >15%, 50/50 vault/burn, PayAI confirmation, USDC remains | swarm/x402_holoio.py implements quotes/accepts/settlement/burns/vault and tests/test_x402_holoio.py; not live; PayAI arbitrary SPL unconfirmed; off until verifiers bond / GAP: Local implementation only; not live on holo-gw |
| K12 | 18.8 | partial | Other coin uses: expert bounties, agent wallets, eval-set bonds, personal-lane training, priority lane (off at launch), relayer/checkpoint pay | Design/local stubs in swarm/coin_spec.py; not live; priority lane off as specified / GAP: Not live |
| K13 | 18.8 | pass | Excluded uses: never sell routing weight, trust, canonical status, audit exemption | Design/tests enforce separation; no such feature exists |
| M01 | 19 | miss | Goal: routed swarm beats named frontier model per task family on same public items fresh seed same scorer, both published | 0 families measured/won; live bench outside=0 / GAP: No frontier family comparison |
| M02 | 19 | miss | Standing order: one rung at a time; next starts only after current published; never skip; two rungs never train at once | H5/H6/H7 training concurrently/unpublished per pod state; not sequential / GAP: Multiple rungs in flight; H5/H6/H7 unfinished |
| M03 | 19 | pass | HoloIO-1 rung publish conditions: score, exact replay two hardware families, served with receipt + /v1/models manifest slot, pinned Solana memo two witnesses, HF+GitHub card | HoloIO-1 5.25M exact codec/cross-machine stress; served /holoio/v1/run Ed25519; /v1/models slot-pinned; HF card staccs/HoloIO-1; GitHub pushed |
| M04 | 19 | partial | HoloIO-2 rung publish conditions (beats prev fresh seed, exact replay 2 HW, served receipt+listed, pinned, public record) | HoloIO-2 14.37M on HF, listed in /v1/models canonical false, seed7007 90.37%; not exact (394/436), not served with receipt, not exact-kernel replay / GAP: Exact replay + live receipt serving missing |
| M05 | 19 | partial | HoloIO-3 rung publish conditions (beats prev fresh seed, exact replay 2 HW, served receipt+listed, pinned, public record) | HoloIO-3 48.1M v4 seed9109 432/436 self-run; HF card published; not exact-kernel replayed 2 HW, not served /holoio/v1/run, no Solana pin / GAP: Exact replay, live serving, pinning missing |
| M06 | 19 | miss | HoloIO-4 publish bar (~150M rung): beats HoloIO-3 fresh seed + all publish conditions | HoloIO-4 143,825,760 params seed9109 428/436 = 98.17% below HoloIO-3 v4 432/436 = 99.08%; card published honest but not promoted / GAP: Did not clear publish bar; not served/pinned |
| M07 | 19 | miss | HoloIO-5/6/7 finish training, fetch checkpoints, eval fresh seed, publish per rung | H5/H6/H7 training incomplete; no final checkpoints/evals/published cards / GAP: Rungs unfinished |
| M08 | 19 | partial | Compute/budget rules: base conditions, cap=min(half Cherry balance, balance-30d live reserve); RunPod half balance; provision/train/copy/delete; kill empty log 15m; record server id/hours/cost | results/budget_policy.json + cherry_budget_cairn.json + runpod_reaper.log/reaper script; pods show multiple concurrent train servers; no full per-rung cost records on all cards / GAP: Multiple concurrent rented servers; budget/cost records incomplete |
| M09 | 19 | partial | Base default abliterated (rank-1 refusal adapter on stock base); quantized repos never bases; receipt names base+adapter | Abliteration artifacts/evals (results/abliteration_eval.json etc); quantized GGUF rejected as base in intake; live served HoloIO-1 no adapter field; Qwen ablit adapter not served exact / GAP: Abliterated default serving with receipt base+adapter not live |
| M10 | 19 | partial | Specialist fleets: per-base LoRA adapters, hfindex signed claims, bases picked by hfindex activity+published rungs, weakest family per base, no duplicate triple claims, candidate vs listed requires nontrainer rerun+exact replay, no block rung | 30 live specialists (Qwen3.5-0.8B and Qwen4-35B-A3B adapters served; 15 claim records in specialist_fleet_claims/fleet registry); exact replay/nontrainer rerun listing gate not done for all; trained on synthetic/public not verified Holosol traffic / GAP: Listing rule (nontrainer rerun/exact replay) and verified-traffic training missing |
| M11 | 19 | partial | Bench speedrun step 1: official harnesses on chi-1 point at /holoio/v1/run, first cycle HoloIO-1 full index + 11 protocol families | Live /holoio/v1/bench cycle running on chi-1+lt-1: index_suites=71, suites_done=19, items_scored=27893, 11 HoloIO protocol rows done, 43 harness_pending; lm_eval runners active / GAP: 43 suites harness pending; outside frontier harnesses not run |
| M12 | 19 | miss | Bench speedrun step 2: HoloIO-2 ported to integer reference kernel, replayed byte-exact on two hardware families, served, benched | HoloIO-2 not exact and not served on integer kernel; no bench row / GAP: Not done |
| M13 | 19 | miss | Bench speedrun step 3: Qwen3.5-0.8B with abliteration adapter on integer CPU kernel, replayed Mac+AMD, served, benched | Qwen3.5-0.8B abliteration adapter artifacts exist but no integer CPU kernel replay/serving on holo-gw / GAP: Not done |
| M14 | 19 | miss | Bench speedrun step 4: each listed specialist then each published rung joins next cycle | Specialists served via aichat Ridge router not exact kernel; no bench rows / GAP: Not done |
| M15 | 19 | partial | Bench index dated file with cairn per add/change/saturation | docs/bench_index.json exists dated; no per-change cairn anchoring/log / GAP: Cairn log missing |
| M16 | 19 | pass | Two bench runners 24/7 on chi-1 and lt-1 active, shared queue leases, item published once/replay check, status both runners box/last item/heartbeat | Live bench endpoint runners=[chi-1,lt-1] heartbeats fresh; results/lm_eval_bench_runner.json runner_services both active, lease/publish checks true / GAP: Item replay-diff handling not fully verified |
| M17 | 19 | partial | Runner watchdog: systemd Restart=always; runner publishing nothing 10min while items wait is killed/restarted and restart logged on bench page | site Bench.tsx stale heartbeat threshold 600s; systemd services exist; restart log on page not verified / GAP: Watchdog kill/restart log not proven |
| M18 | 19 | partial | Cherry boxes run HoloIO work on spare capacity; hourly rentals cap; generator check distinct examples published before train; stop step10k if fixed-seed under bar; keys on servers only signer+memo wallet | results/budget_policy.json, holoio3_v2_generator_check.json, runpod_reaper; H5/H6/H7 still running; keys on servers not audited recently / GAP: Generator/keys/server budget compliance partial; H5/H6/H7 incomplete |
| M19 | 19 | partial | Whole bench index every cycle, all suites started in parallel across chi-1/lt-1/fullstacc-radio; missing harness still row (harness pending); other side HoloIO only for protocol rows/unmatched otherwise | Live bench: index_suites=71, harness_pending=43, holoio_only=11, not_matched=17, status running; runners only chi-1+lt-1 visible (no fullstacc-radio) / GAP: 43 harness pending; fullstacc-radio runner not shown; full index not running |
| M20 | 19 | pass | Per-result publish (not cycle end): signed result published when scored; /holoio/v1/bench and holoio.app/bench show running totals per row with SSE/poll feed | Live rpc.holosol.xyz/holoio/v1/bench 200 schema with running totals per row (items_scored/items_total/status running); holoio.app/bench 200; site Bench.tsx polls and has failed-items drilldown / GAP: Cycle running totals present; SSE endpoint not independently verified |
| M21 | 19 | miss | Any MIME in/any MIME out: pinned deterministic pre/post processors (OCR/layout/ASR/PDF/table/code exec) hashed in receipt; multimodal+audio rows open; non-replay stages bench-only | No pre/post processor pipeline, no MIME adapters, no OCR/ASR/image/table stages, no stage hash in receipt / GAP: Entire MIME pipeline missing |
| M22 | 19 | partial | Never parked: no HoloIO lane pauses for other projects; spare capacity only; ladder never pauses for launch work | No explicit pause found; but H5/H6/H7 concurrent + incomplete and bench pending; operational rule not verified by monitoring / GAP: Not monitored/evidenced |
| IO01 | 20 Chat | partial | OpenAI Chat Completions: /v1/chat/completions, /v1/completions, /v1/models; SSE data chunks + [DONE]; hr1 receipt; official SDK conformance | aichat.fyi /v1/chat/completions + /v1/models + streaming live; /v1/completions 404; receipts HMAC not hr1 Ed25519; no official SDK conformance row / GAP: /v1/completions missing; receipt not hr1; SDK conformance not run |
| IO02 | 20 Chat | miss | OpenAI Responses /v1/responses (input items, tools, reasoning, background) typed SSE events | aichat /v1/responses returned 402 to empty probe; no adapter/conformance / GAP: Not built |
| IO03 | 20 Chat | miss | OpenAI Realtime WebSocket/WebRTC sessions audio frames | No WebRTC/Realtime adapter / GAP: Not built |
| IO04 | 20 Chat | miss | Anthropic Messages /v1/messages, count_tokens, batches; full SSE event set | No Anthropic Messages adapter; aichat /v1/messages 402 probe not implemented / GAP: Not built |
| IO05 | 20 Chat | miss | Google Gemini generateContent/streamGenerateContent/countTokens/Live API | No Gemini adapter / GAP: Not built |
| IO06 | 20 Chat | miss | Ollama /api/chat,/api/generate,/api/tags,/api/embed NDJSON | No Ollama adapter / GAP: Not built |
| IO07 | 20 Chat | miss | llama.cpp/vLLM/TGI/SGLang OpenAI-compatible + native completion/generate | No native server adapter; only aichat custom chat / GAP: Not built |
| IO08 | 20 Chat | miss | Hugging Face Inference task endpoints including SSE text-generation | No HF Inference adapter / GAP: Not built |
| IO09 | 20 Chat | miss | Cohere/Mistral/Groq/Together/DeepSeek/xAI/OpenRouter native chat APIs | No native provider adapters / GAP: Not built |
| IO10 | 20 Chat | miss | AWS Bedrock Converse/ConverseStream, Vertex predict, Azure deployments path | No cloud provider adapters / GAP: Not built |
| IO11 | 20 Modality | miss | Embeddings: OpenAI /v1/embeddings, Gemini embedContent, Cohere embed, Ollama /api/embed | No embeddings endpoint / GAP: Not built |
| IO12 | 20 Modality | miss | Speech to text: OpenAI /v1/audio/transcriptions/translations, Whisper servers, Deepgram-style WebSocket | No ASR adapter / GAP: Not built |
| IO13 | 20 Modality | miss | Text to speech: OpenAI /v1/audio/speech, ElevenLabs-style streaming | No TTS adapter / GAP: Not built |
| IO14 | 20 Modality | miss | Images: OpenAI /v1/images/generations and edits, Gemini image output | No image generation adapter / GAP: Not built |
| IO15 | 20 Modality | miss | Files and batch: OpenAI /v1/files,batches; Anthropic batches; Gemini Files | No files/batch endpoints / GAP: Not built |
| IO16 | 20 Modality | miss | Moderation: OpenAI /v1/moderations | No moderation endpoint / GAP: Not built |
| IO17 | 20 Modality | miss | Rerank: Cohere /rerank, Jina-style rerank | No rerank endpoint / GAP: Not built |
| IO18 | 20 Modality | partial | Input encodings: JSON, multipart/form-data, base64/data URLs, remote URLs, raw bytes with Content-Type | JSON APIs live; aichat UI accepts files/attachments; no generic raw-bytes/multipart/URL contract with hr1 receipt / GAP: Partial only |
| IO19 | 20 Tool/agent | miss | Function calling: OpenAI tools/tool_calls, Anthropic tool_use/tool_result, Gemini functionDeclarations, parallel calls, tool_choice | No tool-calling API shapes / GAP: Not built |
| IO20 | 20 Tool/agent | partial | Structured output: JSON Schema (OpenAI response_format etc) + grammar-constrained decoding GBNF | aichat has structured-output specialist model; no JSON Schema response_format adapter or GBNF constrained decode with exact replay / GAP: Not a real constrained-output adapter |
| IO21 | 20 Tool/agent | partial | MCP client and server: stdio + Streamable HTTP, tools/resources/prompts/sampling/elicitation/server card | Discovery .well-known/mcp.json 200 at rpc.holosol.xyz (holosol-x402 MCP endpoint holosol.xyz/mcp 200) and 2025-03-26 version; no HoloIO MCP adapter/receipt or 2026-07-28 stateless spec / GAP: Only Holosol discovery/card; HoloIO MCP server/client missing |
| IO22 | 20 Tool/agent | partial | A2A (Agent2Agent): agent-card, tasks, streaming updates | rpc.holosol.xyz/.well-known/agent-card.json 200 and /a2a 200 (Holosol RPC agent); no HoloIO model A2A adapter/receipt / GAP: Not a HoloIO adapter |
| IO23 | 20 Tool/agent | miss | Agent Client Protocol and AG-UI editor/UI event streams | No ACP/AG-UI adapter / GAP: Not built |
| IO24 | 20 Tool/agent | partial | OpenAPI: any OpenAPI 3 service as a tool; OpenAPI 3.1 description of every route | Cairn exposes /cairn/openapi.json; HoloIO model/adapter routes have no OpenAPI 3.1 spec / GAP: Not every route; no tool loader |
| IO25 | 20 Tool/agent | partial | x402: HTTP 402 payment for every paid call via PayAI, Solana settlement | x402 v2 live for holosol RPC in USDC; aichat uses prepaid credits not x402; PayAI for HoloIO arbitrary mints unconfirmed; 0 outside x402 buyers / GAP: Not every paid call |
| IO26 | 20 Tool/agent | pass | Discovery: llms.txt, .well-known/x402.json, MCP server card, A2A agent card, /v1/models | Live probes: llms=200, x402=200, mcp_card=200, agent_card=200, /v1/models 200 |
| IO27 | 20 Transport | partial | SSE streaming (all streams same final receipt event) | aichat streaming uses SSE data chunks/[DONE]; signed receipt header synthesized on streaming; no HoloIO hr1 receipt final SSE event for every adapter / GAP: Partial; receipt event not universal |
| IO28 | 20 Transport | miss | WebSocket transport | No WebSocket model adapter / GAP: Not built |
| IO29 | 20 Transport | miss | WebRTC transport | No WebRTC adapter / GAP: Not built |
| IO30 | 20 Transport | miss | NDJSON framing | No NDJSON endpoint / GAP: Not built |
| IO31 | 20 Transport | miss | gRPC transport | No gRPC server / GAP: Not built |
| IO32 | 20 Transport | partial | HTTP/2 chunked transport | Public HTTPS via Cloudflare/RPC likely H2; no explicit chunked streaming contract with receipt / GAP: Not evidenced |
| IO33 | 20 Transport | miss | Vercel AI SDK data stream protocol | No Vercel AI SDK stream adapter / GAP: Not built |
| IO34 | 20 Formats | pass | safetensors served/imported | HoloIO-1/2/3/4 safetensors on HF and local results; served /holoio/v1/run |
| IO35 | 20 Formats | pass | GGUF served/imported (llama.cpp/Ollama users replay locally) | results/holoio-1.gguf + AMD Vulkan/MLX parity evidence (results/e2e, llama_vulkan_bench scripts); GGUF rejected as intake base but supported export |
| IO36 | 20 Formats | miss | ONNX export/served/imported | No ONNX artifact/export / GAP: Not built |
| IO37 | 20 Formats | partial | Chat templates: base repo Jinja applied exactly as tokenizer_config ships | HF cards/repos use base templates; no exact-template conformance receipt/test evidence / GAP: Not explicitly verified |
| IO38 | 20 Formats | pass | LoRA and rank-1 adapters as safetensors | results/adapters_lora + Qwen specialist adapters safetensors + abliteration rank-1 adapter artifacts |
| IO39 | 20 Bench tie-in | miss | Every protocol adapter has its own bench conformance row (official SDK request/response round trip, streaming order, tool round trip, errors) | Live bench rows are suites only; no adapter conformance rows / GAP: Not built |
| OR01 | 20 20.1 Organ | miss | Organ: hr1 receipt on every success, on every adapter and transport | Only HoloIO-1 /holoio/v1/run has Ed25519 hr1; aichat HMAC not stranger-checkable; most adapters/transports absent / GAP: Not every adapter/transport |
| OR02 | 20 20.1 | partial | Organ: SSE transport | aichat SSE streaming live; not all adapters; no hr1 final event / GAP: Partial |
| OR03 | 20 20.1 | miss | Organ: WebSocket transport | No WebSocket |
| OR04 | 20 20.1 | miss | Organ: WebRTC transport | No WebRTC |
| OR05 | 20 20.1 | miss | Organ: NDJSON framing | No NDJSON |
| OR06 | 20 20.1 | miss | Organ: gRPC transport | No gRPC |
| OR07 | 20 20.1 | miss | Organ: Vercel AI SDK data stream | Not built |
| OR08 | 20 20.1 | partial | Organ: OpenAI Chat Completions shape | aichat OpenAI-like /v1/chat/completions + /v1/models + SSE / GAP: No /v1/completions; HMAC receipt; SDK conformance missing |
| OR09 | 20 20.1 | miss | Organ: Open Responses spec adapter | Not built |
| OR10 | 20 20.1 | miss | Organ: Anthropic Messages full SSE event set | Not built |
| OR11 | 20 20.1 | miss | Organ: JSON Schema 2020-12 + grammar-constrained output greedy | Not built (structured-output specialist is not constrained decoder) |
| OR12 | 20 20.1 | partial | Organ: MCP 2026-07-28 stdio + Streamable HTTP stateless server/discover/MRTR/resultType/cache TTL | Holosol x402 MCP discovery card/endpoint live (2025-03-26); no HoloIO 2026-07-28 MCP / GAP: Wrong scope/revision |
| OR13 | 20 20.1 | partial | Organ: x402 through PayAI | x402 v2 live on holosol USDC; PayAI HOLOIO/SPL unconfirmed; not every HoloIO paid call / GAP: Partial |
| OR14 | 20 20.1 | pass | Organ: Discovery llms.txt, .well-known/x402.json, MCP server card, A2A agent card | All four live 200 at rpc.holosol.xyz; /v1/models live |
| OR15 | 20 20.1 | partial | Organ: safetensors plus repo Jinja chat template byte-exact | Safetensors live/HF; exact Jinja template replay not evidenced / GAP: Template exactness unverified |
| OR16 | 20 20.1 | miss | Should be: Gemini generateContent + streaming | Not built |
| OR17 | 20 20.1 | partial | Should be: Ollama and llama.cpp server shapes | GGUF artifact exists; server API shapes not implemented / GAP: Only artifact |
| OR18 | 20 20.1 | miss | Should be: Function calling in OpenAI/Anthropic/Gemini shapes | Not built |
| OR19 | 20 20.1 | partial | Should be: A2A protocol | Holosol agent card + /a2a live (RPC agent); no HoloIO adapter / GAP: Different product |
| OR20 | 20 20.1 | miss | Should be: MCP tasks extension tasks/get polling | Not built |
| OR21 | 20 20.1 | miss | Should be: MCP Apps extension UI resources | Not built |
| OR22 | 20 20.1 | partial | Should be: OpenAPI 3.1 description of every route | Cairn openapi.json exists; HoloIO routes missing / GAP: Partial |
| OR23 | 20 20.1 | miss | Should be: OpenTelemetry GenAI conventions + traceparent in MCP _meta | Not built |
| OR24 | 20 20.1 | miss | Should be: Embeddings and rerank | Not built |
| OR25 | 20 20.1 | pass | Should be: GGUF export | HoloIO-1 GGUF exists and runs in llama.cpp Vulkan parity tests |
| OR26 | 20 20.1 | miss | Can be: OpenAI Realtime / Gemini Live | Not built |
| OR27 | 20 20.1 | miss | Can be: Speech to text, text to speech, images via MIME pipeline | Not built |
| OR28 | 20 20.1 | miss | Can be: Files and batch endpoints | Not built |
| OR29 | 20 20.1 | miss | Can be: Cohere/Mistral/Groq/Together/DeepSeek/xAI/OpenRouter native shapes | Not built |
| OR30 | 20 20.1 | miss | Can be: Bedrock Converse/Vertex/Azure shapes | Not built |
| OR31 | 20 20.1 | miss | Can be: Agent Client Protocol / AG-UI | Not built |
| OR32 | 20 20.1 | miss | Can be: ONNX export | Not built |
| OR33 | 20 20.1 | miss | Can be: other agent payment protocols (AP2/Stripe ACP/MPP) | Not built |
| BD01 | 20 20.2 | pass | holoio.app/bench opens with digest then table generated from cycle JSON, never hand-written | Live https://holoio.app/bench 200; live /holoio/v1/bench 200 emits cycle/rows/counts consumed by site Bench.tsx |
| BD02 | 20 20.2 | pass | Digest line 1: cycle id, start, progress suites done/index, items scored/total, running/finished | Live bench: cycle_id=20261217T040000Z, started_unix set, suites_done=19, index_suites=71, items_scored=27893, status=running |
| BD03 | 20 20.2 | partial | Digest line 2: model, seed, boxes that ran it, cost so far USD | Live bench has model=HoloIO-1, seed, harness_box=chi-1+lt-1, per-row costs; top-level cost-so-far field not verified / GAP: Digest cost so far missing/not shown |
| BD04 | 20 20.2 | pass | Digest line 3: counts only - suites with outside number, HoloIO only, harness pending | Live bench counts={'harness_pending': 43, 'holoio_only': 11, 'not_matched': 17, 'outside': 0} |
| BD05 | 20 20.2 | miss | Digest line 4: biggest change since last finished cycle as a number, no adjective | No previous finished cycle comparison / biggest-change field in live bench JSON / GAP: Not implemented |
| BD06 | 20 20.2 | partial | Each row line 1: what suite tests in under 15 words from fixed description file per suite | Live bench rows have descriptions; not verified all under 15 words or sourced from fixed description file / GAP: Unverified |
| BD07 | 20 20.2 | partial | Each row line 2: score as passed/total and percent | Rows have passed/items; some rows items=null (harness pending); percent computed in UI; not all rows scored / GAP: Pending rows lack score |
| BD08 | 20 20.2 | partial | Each row line 3: outside number with source+date, or why none (HoloIO only/harness pending/not matched yet) | Live rows have label holoio_only/harness_pending/not_matched and other_side; no source URL/date fields and 0 outside rows / GAP: No outside citations |
| BD09 | 20 20.2 | partial | Each row line 4: harness and shot count, plus note if published number used different setting | Live rows include harness and shots; no different-setting note field / GAP: Note missing |
| BD10 | 20 20.2 | partial | Each row line 5: 13-gram overlap count or 'overlap unchecked' | Live rows have overlap_13gram=0 non-null of 71 (all unchecked); UI may show unchecked / GAP: No actual counts |
| BD11 | 20 20.2 | pass | Each row line 6: link to failed items for that row | site Bench.tsx FailedItemsBlock + per-row failed items drilldown implemented |
| BD12 | 20 20.2 | partial | Banned words stay banned on bench page (beat, win, frontier, best) and no winner colour | Bench.tsx has no victory colour; live JSON has not_a_win/self_run/canonical; verify_marketing_claims covers site copy, but bench page not specifically scanned / GAP: Not explicitly tested |
