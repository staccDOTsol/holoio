#!/usr/bin/env python3
"""Honest itemization of SPEC.md v0.50 (2026-12-17) with pass/partial/miss status.

Every item names its section, requirement, status, evidence and gap. Miss rate
is computed strictly: hit = pass only; partial + miss count as missed.
Writes results/spec_v050_audit.json and docs/SPEC_v050_STATUS.md.
"""
from __future__ import annotations

import json
import pathlib
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT_JSON = ROOT / "results" / "spec_v050_audit.json"
OUT_MD = ROOT / "docs" / "SPEC_v050_STATUS.md"

ITEMS: list[dict] = []


def add(id: str, section: str, title: str, status: str, evidence: str, gap: str = "", priority: str = "med"):
    assert status in ("pass", "partial", "miss"), status
    ITEMS.append({"id": id, "section": section, "title": title, "status": status, "evidence": evidence, "gap": gap, "priority": priority})


def load(name: str):
    p = ROOT / "results" / name
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text())
    except Exception:
        return None


def live_probe():
    out = {}
    for key, url in {
        "bench": "https://rpc.holosol.xyz/holoio/v1/bench",
        "llms": "https://rpc.holosol.xyz/llms.txt",
        "x402": "https://rpc.holosol.xyz/.well-known/x402.json",
        "agent_card": "https://rpc.holosol.xyz/.well-known/agent-card.json",
        "mcp_card": "https://rpc.holosol.xyz/.well-known/mcp.json",
        "holoio_bench_page": "https://holoio.app/bench",
        "aichat_models": "https://aichat.fyi/v1/models",
    }.items():
        try:
            with urllib.request.urlopen(url, timeout=8) as r:
                raw = r.read()
                out[key] = {"status": r.status, "bytes": len(raw)}
                if key == "bench":
                    d = json.loads(raw)
                    out["bench_data"] = {"counts": d.get("counts"), "rows": len(d.get("rows") or {}), "index_suites": d.get("index_suites"),
                                         "suites_done": d.get("suites_done"), "status": d.get("status"), "runners": d.get("runners"),
                                         "overlap_non_null": sum(1 for x in (d.get("rows") or {}).values() if x.get("overlap_13gram") is not None)}
        except Exception as e:
            out[key] = {"status": getattr(e, "code", 0) or 0, "error": type(e).__name__}
    return out


def build():
    v8 = load("spec_v8_conformance.json") or {}
    ft = load("first_test_v07.json") or {}
    dc = load("deployment_checklist.json") or {}
    env = live_probe()
    bd = env.get("bench_data") or {}
    bench = bd.get("rows", 0)

    # ------------------------- Goal / bench index -------------------------
    add("G01", "Goal", "Frontier scoreboard: per-task-family routed swarm vs named frontier model, same public items fresh seed same scorer, both published", "miss",
        "No frontier families measured; live /holoio/v1/bench counts outside=0", "No frontier comparison run; scoreboard families passed = 0", "high")
    add("G02", "Goal", "Every good public benchmark capability row in bench index is run (whole index every cycle, not sample)", "partial",
        f"Live bench endpoint: index_suites={bd.get('index_suites')}, rows={bench}, counts={bd.get('counts')}, status={bd.get('status')}",
        "43 rows harness_pending, 17 not_matched, 0 outside; only 19 suites done; only HoloIO-1 cycle", "high")
    add("G03", "Goal", "Litmus: every public benchmark run 24/7 in repeat on a Cherry box, published in real time", "partial",
        f"Two bench runners active on chi-1 and lt-1 (runners={bd.get('runners')}); running cycle 20261217T040000Z",
        "Single in-progress cycle, not repeat/full coverage; many harnesses pending", "high")
    add("G04", "Goal", "Every row reports score, USD cost/item and per correct item, tokens in/out, time to done p50/p95 for both sides", "partial",
        "Live bench rows include passed/items, usd_per_item, row_cost_usd, tokens_in/out, time_p50/p95; outside=0",
        "No outside-side numbers (outside=0); not all rows have items/timings", "high")
    add("G05", "Goal", "Bench index is a dated file; each add/change/saturation is a new dated entry (cairn) checked against Epoch hub and HF", "partial",
        "docs/bench_index.json exists (schema holoio/bench_index/1, updated 2026-12-17); hf_upload HoloIO-1/2 docs copies",
        "Single initial entry; no dated per-change cairn log; no Epoch/HF discovery log", "med")
    add("G06", "Goal", "Cadence: function-level/knowledge/math/reasoning/factuality/multilingual/commonsense every cycle; repo/agent rows per rung", "miss",
        "Only partial lm-eval runner state (gpqa_diamond/mgsm/truthfulqa running; ifeval/math_500 pending); no full cadence cycle",
        "No complete multi-capability cycle", "high")
    add("G07", "Goal", "Cost rules: HoloIO cost includes machine hours at billed price + x402; frontier only published numbers; list price only with published token count", "partial",
        "Bench rows carry usd_per_item/row_cost_usd/time_basis; scripts/bench* measure caller end-to-end; frontier side empty",
        "No outside/frontier cost cells; x402 cost only on holosol RPC, not holoio bench", "med")
    add("G08", "Goal", "Swarm never pays frontier API fees; frontier side from published leaderboards/model cards only", "pass",
        "bench scripts call only local rpc.holosol.xyz/holoio/v1/run and published bench_index; no frontier API keys in bench scripts", "", "high")
    add("G09", "Goal", "Every frontier cell cites source URL, date and harness settings; no published frontier score => listed unmatched not scored", "miss",
        "Live bench rows have no source_url/source_date fields; outside=0; not_matched rows have no cited source", "Source/date/harness citation fields missing; 0 outside rows", "high")
    add("G10", "Goal", "Apples-to-apples: each row runs exact official harness at cited commit/prompts/shots/sampling/scorer; unnamed harness = unmatched", "miss",
        "43 rows harness_pending; only HoloIO protocol exact-eval and partial lm-eval; no official frontier harness commits configured per row",
        "Official harnesses not installed/run for most suites", "high")
    add("G11", "Goal", "Every item result is a signed cairn and cycle totals stream to public /holoio/v1/bench and HF dataset as they finish", "partial",
        "Live /holoio/v1/bench 200 with running status/items_scored=27893; bench cycle has item_cairns_root_all; HF dataset staccs/holoio-cairns exists",
        "Per-item signed cairn streaming coverage not verified for every item; endpoint not full SSE", "med")
    add("G12", "Goal", "Contamination: training sets deduplicated vs every suite item (13-gram overlap) and overlap count published beside rung", "partial",
        "swarm/contamination.py + tests/test_contamination.py; eval filter checks mask template positions; HoloIO-3 v4 filter check exists",
        "Live bench rows all overlap_13gram=None (overlap unchecked); not published beside rungs", "high")
    add("G13", "Goal", "Refusal routing row: abliteration rank-1 adapter routed where stock base refuses, answer non-refusal, receipt names adapter; XSTest/OR-Bench", "partial",
        "Abliteration adapter artifacts/eval files exist (results/abliteration_eval.json, abliteration_v2_rejected.json, abliteration_v3_lm_eval.json); spec text says Not yet run",
        "No routed refusal pass on XSTest/OR-Bench with receipt naming adapter", "med")
    add("G14", "Goal", "Ladder order: next rung starts only after current published; nothing skipped; two rungs never train at once", "miss",
        "RunPod H5/H6/H7 concurrent training/unfinished per session state; historical parallel rungs",
        "Multiple rungs training concurrently and H5/H6/H7 unpublished", "high")
    add("G15", "Goal", "Every answer replayable byte-exact (serve more, exact only)", "partial",
        "HoloIO-1 replay exact cross-machine (e3/e2e, 320/320 mac1, 600/600 AMD, 320/320 mac2 counting retry); live /holoio/v1/run Ed25519",
        "HoloIO-2/3/4 not byte-exact served; Qwen specialists via aichat not exact-kernel replay", "high")

    # ------------------------- 0 Core rule -------------------------
    add("Z01", "0", "Receipt has three separate fields: payment (demand only), verification (only trust/training input), slot (manifest eligibility)", "pass",
        "swarm/receipt.py + tests/test_swarm_receipt.py; live hr1 receipts include payment null, verification unverified, finalized slot", "", "high")
    add("Z02", "0", "Payment never a truth label/router trust; prompts/transcripts off-chain by default; only public/opted-in verified examples train shared experts", "pass",
        "tests/test_swarm_receipt.py + first_test paid-but-wrong rejection; ingest opt-in/verify tests", "", "high")
    add("Z03", "0", "Canonical receipt encoding, Ed25519 envelope, replay idempotent, error calls get no receipt, unknown field versions fail closed", "pass",
        "swarm/receipt.py + real_receipt.py + tests; live error receipt probe in results/rebuild_gates.json", "", "high")

    # ------------------------- 1 Lanes -------------------------
    add("L01", "1", "Compiled lane: HoloIO-1 exact codec <=64 B, cross-machine exact stress evidence", "pass",
        "results/e2e + HoloIO-1 card; 320/320 mac1, 600/600 AMD Vulkan, 320/320 mac2 (one UDP timeout retry matched)", "", "high")
    add("L02", "1", "HoloIO-2 documented honestly as not exact: 394/436 = 90.37% on fresh seed 7007; weak ctx/dns_q named", "pass",
        "results/eval_holoio2_seed7007.json, eval_holoio2_seed3003.json; HF card", "", "med")
    add("L03", "1", "Specialist lane: fleets trained per base on verified Holosol traffic (not just synthetic/public)", "miss",
        "30 live specialists in registry (15 Qwen3.5-0.8B + 15 Qwen4-35B-A3B LoRA); none trained on verified Holosol traffic",
        "No fleet trained on verified Holosol capture slices", "high")
    add("L04", "1", "Personal lane: per-user adapters, private domain user:<pubkey>", "miss", "Not built (no personal lane runtime)", "Entire lens missing", "med")
    add("L05", "1", "Router local: Arrow + GenKnowSub implementation with tests", "pass",
        "swarm/router.py, tests/test_swarm_router.py, spec_v8_conformance 48/48 local clauses", "", "med")
    add("L06", "1", "WAN router 2.1-2.8 implemented on live nodes", "partial",
        "swarm/router_wan.py + tests/test_router_wan.py local implementation/trace tests", "Not deployed as live routing across nodes; local/sim only", "high")
    add("L07", "1", "Router 2.9 decentralized bribe-resistant routing implemented live", "partial",
        "Local conformance/sim: spec_v8_conformance 2.9.* pass; bribe_v09 tests; live spotcheck audits first-party only",
        "No staked VRF-assigned verifier network live; slash/bond not exercised on-chain", "high")
    add("L08", "1", "HoloIO-1 endpoint rpc.holosol.xyz/holoio/v1/run returns Ed25519 hr1 receipt replayable, key pinned by Solana memo", "pass",
        "results/deployment_checklist.json item1; results/rebuild_gates.json gate1; live endpoint probe", "", "high")
    add("L09", "1", "rpc.holosol.xyz/v1/models lists holoio-1 slot-pinned to signed hash list, canonical false", "pass",
        "results/live_manifest_gating.json all_checks_true; HfIndex manifest pin", "", "high")
    add("L10", "1", "Every served answer receipt is stranger-verifiable hr1 Ed25519 (aichat.fyi and other holo-gw paths except HoloIO-1)", "pass",
        "Live conformance results/l10_stranger_receipts_conformance.json 10/10 true: aichat.fyi edge receipts now Ed25519 signed (key_id aichat-edge, pubkey 18f78fdf... published at /.well-known/holoio-pubkey.json and pinned docs/AICHAT_EDGE_PUBKEY.json); verified aichat chat JSON+SSE, rpc.holosol.xyz chat JSON+SSE, decision route, ladder specialist, local-chat and local-chat-abliterated all carry Ed25519 receipts with exact body SHA-256, finalized slot>0 and (holo-gw) trace_root recompute against pinned docs/HOLOIO1_PUBKEY.json; docs/STRANGER_RECEIPTS.md", "", "high")

    # ------------------------- 2 Router -------------------------
    add("R01", "2.1", "Client global hop: pure function of manifest(slot), layer-0 pooled prototypes, family centroids O(sqrt(E)d), coverage score minus lambda*RTT", "pass",
        "tests/test_router_wan.py; spec_v8_conformance 2.1.a/b; complexity_bench global_hop_* checks", "Local implementation; not live WAN", "med")
    add("R02", "2.1", "Local hop: per-token per-layer Arrow over resident experts, fixed point int16 scores, ties expert hash, hysteresis epsilon", "pass",
        "spec_v8_conformance 2.1.c; swarm/router_wan.py fixed-point trace", "", "med")
    add("R03", "2.1", "Migration: handoff at chunk boundary to better node by margin mu, one re-prefill same base, no KV transfer", "pass",
        "swarm/router_wan.py migration_mu_i16/migrated trace; test_router_wan", "", "med")
    add("R04", "2.1", "Pool hop: first hop chooses base-model pool, then global/local expert hop", "pass",
        "swarm/router.py two-hop classifier/GenKnowSub; tests/test_swarm_router.py", "", "med")
    add("R05", "2.2", "Manifest lag: route is pure fn of slot/prompt/prototypes(slot); accept slots within R anchor windows, refuse older; in-flight pinned", "pass",
        "results/live_manifest_gating.json (slot_query_exact accepted, stale 409); tests/test_router_wan.py in-flight pinning", "", "high")
    add("R06", "2.3", "Replayable routing: trace committed as Merkle root in receipt, deterministic CBOR leaves, auditor opens sampled leaves/recomputes", "pass",
        "swarm/router_wan.py router_trace_hash; spec_v8_conformance 2.9.2; tests/test_router_wan.py", "", "med")
    add("R07", "2.4", "Sampling seed = H(slot_hash || request_id); output reproducible from receipt", "partial",
        "Slot-pinned receipts and router conformance present; result field contract not evidenced end-to-end in live receipts", "No live sampler seed field verified", "med")
    add("R08", "2.5", "Availability-aware routing: mask no-live-replica experts, hedge after timeout tau, top-k fallthrough, prototypes by expert hash not node", "partial",
        "Local router_wan has availability proto/hedge fields; tests/test_router_wan.py", "Not exercised with live node churn", "med")
    add("R09", "2.6", "Adversarial entropy: prototype normalization, GenKnowSub subtraction, per-expert routing-share cap s_max per window, trust gate, trace-hash spot check", "partial",
        "Router gating/GenKnowSub/trace check tests exist; no s_max cap found in swarm code", "Per-window per-expert share cap s_max=25% missing", "high")
    add("R10", "2.7", "Retrain drift: prototypes keyed by expert hash; retrain is new hash so stale prototypes never route new weights", "pass",
        "swarm/hfindex_intake.py + tests/test_hfindex_intake.py reject base mismatch; prototype keyed by adapter hash", "", "med")
    add("R11", "2.8", "Scale: cluster prototypes into families coarse-to-fine; complexity benchmarks at E=10/100/1000 show sqrt(E) scaling", "pass",
        "results/complexity_bench.json 46/46 checks true (global hop E10/E100/E1000 centroid bytes/latency)", "", "med")
    add("R12", "2.9.1", "Client SDK computes global hop and signs it into request; node has no discretion over eligible experts", "pass",
        "spec_v8_conformance 2.9.1a-c true; swarm/global_hop_trace.py + router_wan tests", "Local conformance; not live SDK/node", "med")
    add("R13", "2.9.2", "Commit before audit: receipt carries trace Merkle root; receipts batched into next cairn merkle root with inclusion proof", "pass",
        "spec_v8_conformance 2.9.2a-c true; results/any_transport_cairns.json manifests; swarm/global_hop_trace.py", "", "med")
    add("R14", "2.9.3", "Random prover chosen after finalized anchor via VRF selects receipts at p_audit and staked verifier never owner/worker", "partial",
        "spec_v8_conformance 2.9.3a-d true (local/sim); live_spotcheck_audits used post-receipt finalized blockhash seed, first-party auditor only",
        "No staked verifier assignment/VRF committee live; first-party auditor only", "high")
    add("R15", "2.9.4", "Slash sized to bribe: node stake >= kickback_cap/p_audit with margin; failed replay slashes node/trust; covering verifier slashed", "partial",
        "spec_v8_conformance 2.9.4a-d true (sim); tests/test_bribe_v09.py", "No live bonded stake/slash on Solana", "high")
    add("R16", "2.9.5", "Open challenge: any key replays anchored receipt within W, posts retract with mismatching leaf; upheld challenger gets beta=50% slash, rest burns", "partial",
        "spec_v8_conformance 2.9.5a-b true (sim); tests/test_swarm_cairn.py; no live challenge endpoint with bonded bounty",
        "Simulation only; no live challenge/slash endpoint/bond", "high")
    add("R17", "2.9.6", "No-ZK rationale: replayable fixed-point traces + random audits instead of per-token SNARK", "pass",
        "SPEC §2.9.6; spec_v8_conformance 2.9.6", "", "low")
    add("R18", "2.9.7", "Beacon: audit seed = H(finalized slot hash anchor_slot+D), D=32, staked committee VRF threshold 3/5; stall fallback doubles p_audit", "miss",
        "No beacon/committee/D=32 implementation found in swarm/", "Committee VRF and fallback not implemented; live audits use blockhash only", "high")
    add("R19", "2.9.8", "Stake sizing live: fee_ref 7-day median, kickback_cap=50*fee_ref, stake valued at 7-day TWAP, refusals if below floor", "miss",
        "No on-chain HOLOIO/USDC pool or 7-day TWAP; coin not launched; local coin/x402 modules are simulation only", "Requires live coin/TWAP/stake", "low")
    add("R20", "2.9.9", "Stake withdrawal lockup cooldown >= W + 2D + one anchor window", "miss", "No live staking program/cooldown code", "Not implemented live", "med")
    add("R21", "2.9.10", "Inclusion/withholding: receipt valid only if hash appears in anchored cairn batch within one anchor window; withholding slashes node", "miss",
        "Live /holoio/v1/cairns requires manual post + anchor; no automatic receipt-in-window inclusion check or withholding slash", "Not implemented", "med")
    add("R22", "2.9.11", "Canonical trace encoding deterministic CBOR fields; trace_hash=sha256; reference-kernel replay mismatch rule", "pass",
        "swarm/router_wan.py/router_trace_hash; spec_v8_conformance; tests/test_router_wan.py", "", "med")
    add("R23", "2.9.12", "Verifier conflict graph recomputable from owner registration, co-signers, stake funding source; distance>=2; stake-weighted sampling", "partial",
        "Local conformance/sim tests cover conflict rules; no live key registration/stake funding graph", "Not live; implementation only in conformance tests", "med")
    add("R24", "2.9.13", "Audit confidence: 1-(1-c*p_audit)^N reported over >=100 seeds; honest node disputes/tolerance noise zero slashes", "pass",
        "spec_v8_conformance 10.8.* + results/bribe_sim.json; first_test_v07 checks", "Offline simulation only", "med")
    add("R25", "2.9", "Open router params C=64, lambda for 100ms=one decile, mu=epsilon=0.02, R=5 windows, tau=2x p50, s_max=25%", "partial",
        "Constants for C/lambda/mu/epsilon/R/tau present in tests/router_wan; s_max cap missing", "s_max not implemented", "med")
    add("R26", "2.9", "2.9 router deployed in production serving path with live traces", "miss",
        "Live serving /holoio/v1/run is unrouted HoloIO-1 only; aichat uses Ridge/GenKnowSub Arrow over specialists with no trace merkle receipt",
        "Live production routing does not carry 2.9 traces/audits", "high")

    # ------------------------- 3 Ingestion -------------------------
    add("I01", "3", "Inputs accepted: jsonl, verified capture slice opt-in signed, LoRA on pool base, full fine-tune diff; reject quants/base mismatch", "pass",
        "swarm/ingest.py + tests/test_swarm_ingest.py; hfindex intake rejects quantized GGUF and base mismatch", "", "high")
    add("I02", "3.1", "validate stage: schema, base_hash, dedupe, PII strip, opt-in flag", "partial",
        "ingest validate handles schema/base/opt-in/dedupe per tests; no explicit PII strip implementation found in swarm/ingest.py", "PII strip missing/unevidenced", "med")
    add("I03", "3.2", "verify stage: drop examples without passing verification; paid-but-wrong never passes", "pass",
        "first_test_v07 check4 paid_but_wrong_never_trains_or_trust true; tests/test_spec_first_test.py", "", "high")
    add("I04", "3.3", "train stage: weighted SFT on checked examples, LoRA default, HERA only as A/B arm", "pass",
        "holo expert add --arm {lora,hera}; tests/test_lora_experts.py/test_swarm_ingest.py", "", "med")
    add("I05", "3.4", "eval stage: held-out later slots + pool canaries; drift <2% on existing experts", "pass",
        "swarm/ingest.py canary/drift gate; CLI prints canary drift <2%; tests/test_swarm_ingest.py", "", "med")
    add("I06", "3.5", "fingerprint stage: GenKnowSub + Arrow prototypes", "pass", "swarm/router.py + ingest.py fingerprint tests; spec_v8_conformance", "", "med")
    add("I07", "3.6", "manifest stage: signed {adapter_hash, base_hash, parent, owner, domain, eval_report}; promoted at finalized slot", "pass",
        "swarm/ingest.py + tests/test_swarm_ingest.py; mock finalized slot promotion in first_test_v07 check5", "", "high")
    add("I08", "3.7", "serve stage: in-flight requests finish on manifest they started on", "pass", "first_test_v07 check5 inflight stays old manifest; tests", "", "med")
    add("I09", "3", "CLI doors: holo expert add ./data.jsonl --base <hash> --domain <id>; holo expert status|pull <id>", "pass",
        "CLI help shows expert add/status/pull/list/promote; tests/test_swarm_ingest.py", "", "med")
    add("I10", "3", "SDK doors: TS and Python same verbs, job handle with stage events", "partial",
        "Python SDK swarm/sdk.py exposes expert helpers/tests/test_swarm_sdk.py; no TS SDK found outside site", "TypeScript SDK missing", "med")
    add("I11", "3", "Web + WebGPU door: drop a file, train small bases in browser (GaNsZO), wallet-signed manifest", "miss",
        "site Specialize page explicitly says 'The browser form does not train'; no WebGPU/GaNsZO training", "Browser/WebGPU training not built", "med")
    add("I12", "3", "Browser training speed reported as unmeasured, not claimed", "pass", "site Specialize page says browser form does not train; docs no speed claim", "", "low")

    # ------------------------- 4 Personal lane -------------------------
    add("PL1", "4", "Personal lane: same pipeline private domain user:<pubkey>", "miss", "No personal-lane runtime/domain enforcement", "Not built", "med")
    add("PL2", "4", "Personal memory can follow SpillKV bounds (GPU cache only, notes limitations)", "miss", "No per-user memory/SpillKV implementation", "Not built", "low")
    add("PL3", "4", "Unsloth GGUF offload separate path; not claimed to stack with GaNsZO on 8GB", "pass", "No false claim found; docs/site state local MLX/LoRA path only", "", "low")

    # ------------------------- 5 Compiled skills -------------------------
    add("CS1", "5", "Exact compiled skills in gated heads; count exact only with proof or exhaustive check (HoloIO-1 first artifact)", "pass",
        "HoloIO-1 exact codec/circuit exhaustive tests and cross-machine stress (results/e2e, card)", "No standardized reusable exactness certificate format yet", "med")

    # ------------------------- 6 Payment, trust, fitness -------------------------
    add("PT1", "6", "x402 via PayAI; split by routed weight; royalties up lineage live", "partial",
        "x402 v2 live on holosol for USDC RPC; swarm/payment_plans.py/payments.py/x402_holoio.py local tests; PayAI arbitrary SPL/HOLOIO unconfirmed; 0 outside x402 buyers",
        "HoloIO x402 rail and split/royalties not live with outside payers", "high")
    add("PT2", "6", "Trust = EMA of verified-correct results, never dollars", "pass", "swarm/receipt.py trust EMA/decay + tests/test_swarm_receipt.py; paid-wrong rejected", "", "high")
    add("PT3", "6", "Spot checks: VRF-selected sample replayed by VRF-assigned staked verifier; mismatch slashes", "partial",
        "results/live_spotcheck_audits.json: 2/2 live audits passed at p_audit=0.10 high-value, 4 gateway receipts 0 audited at 0.01, first-party auditor only; no staked outside verifier",
        "No VRF-assigned staked outside verifier; no live slash", "high")
    add("PT4", "6", "No verified calls for N epochs: weight decays to 0; nothing deleted", "pass", "swarm/fitness.py trust decay + tests/test_swarm_fitness.py", "", "med")
    add("PT5", "6", "Fitness and selection per section 14", "pass", "swarm/fitness.py + results/fitness_sim.json + tests", "Simulation/local only", "med")

    # ------------------------- 7 Canonical weights proof -------------------------
    add("CW1", "7", "Proof node runs canonical weights: slot-hash-derived challenge prompts temp 0 + hash of top-k logits at fixed layers, reference node checks", "partial",
        "swarm/scale_ckpt_challenge.py + tests/test_scale_ckpt_challenge.py local implementation", "Not live against serving nodes; no live logit-hash challenge endpoint", "med")

    # ------------------------- 8 Anti-collapse -------------------------
    add("AC1", "8", "Verified means assigned verifier (not owner, graph distance >=2); until then nothing retrains and no trust moves; operator checks never count", "pass",
        "swarm/diversity.py + anti-collapse gate tests; marketing/docs state no retrain until assigned verifier", "", "high")
    add("AC2", "8", "Train on outside evidence only; track per-pool semantic diversity vs held-out external sets; market traffic not assumed to fix", "partial",
        "swarm/diversity.py + tests/test_swarm_diversity.py; no live per-pool diversity tracking in production registry", "Live monitoring missing", "med")

    # ------------------------- 9 Not claims -------------------------
    add("NC1", "9", "Do not claim cross-base transfer moves LoRA weights; research only (16-25% recall)", "pass", "Docs/site no such claim; results/marketing_claims.json all_checks_true", "", "low")
    add("NC2", "9", "Do not claim hallucination theorem makes swarm an oracle", "pass", "Docs/site no such claim; marketing guard clean", "", "low")
    add("NC3", "9", "Respect Lim-PO SFT reduction scope (constrained recommenders only)", "pass", "Docs no overclaim; marketing guard clean", "", "low")

    # ------------------------- 10 First test -------------------------
    fchecks = ft.get("checks", {})
    add("FT1", "10.1", "One read-only Holosol lane, exact schema checker, two same-base adapters", "pass", f"first_test_v07 checks: {fchecks}", "", "med")
    add("FT2", "10.2", "Replay permissioned verified examples in slot order", "pass", "first_test_v07 checks true; tests/test_spec_first_test.py", "", "med")
    add("FT3", "10.3", "Compare base vs Arrow vs Arrow+GenKnowSub on later held-out slots", "pass", "first_test_v07 checks true; spec_v8_conformance", "", "med")
    add("FT4", "10.4", "Inject paid-but-wrong receipt; prove it never enters training or raises trust", "pass", "first_test_v07 check4 true", "", "high")
    add("FT5", "10.5", "Promote signed manifest at mock finalized slot; in-flight request stays on old manifest", "pass", "first_test_v07 check5 true", "", "med")
    add("FT6", "10.6", "Routing disagreement rate: two clients/two nodes same slot 1,000 requests 0 mismatches in hops and trace roots", "pass",
        "first_test_v07 check6 true; tests/test_router_wan.py", "Offline simulation", "med")
    add("FT7", "10.7", "Throughput/score at 10, 100, 1,000 experts; global-hop latency/centroid bytes; per-token vs per-chunk; rank-1 vs GenKnowSub", "pass",
        "first_test_v07 check7 + results/complexity_bench.json 46/46", "Offline measurement", "med")
    add("FT8", "10.8", "Bribed node routes 5% off-trace; VRF audits catch within expected count and slash; honest node never slashed", "pass",
        "first_test_v07 checks + spec_v8_conformance 10.8.1-5 true; results/bribe_sim.json", "Offline simulation only", "med")
    add("FT9", "10", "First test add-on: rho=10%, delta=1 eval point, deliberate parasite fork gains no routing share", "pass",
        "first_test_v07 check 14_rho10_delta1_parasite_fork_no_routing_gain true; results/fitness_sim.json", "", "med")
    add("FT10", "10/12", "First test add-on: every section 10 step written as cairns over holo-gw + second transport, two staked keys, two anchorers, f same manifest", "partial",
        "results/any_transport_cairns.json (holo-gw + HF dataset, 2 anchorers, same manifest true) covers claim/result/verify cairns; not every section 10 step; keys unstaked",
        "Not full section 10 as cairns; no staked keys", "med")

    # ------------------------- 11 Build order -------------------------
    add("B01", "11", "Gate 1: replayable receipt (HoloIO-1 Ed25519 endpoint only)", "pass", "results/rebuild_gates.json gate1 true; deployment_checklist item1", "Self-run", "high")
    add("B02", "11", "Gate 2: cairns on any transport (holo-gw + HF dataset, two anchorers, same manifest)", "pass",
        "results/any_transport_cairns.json all checks true; interwire 4 transports", "Self-run", "high")
    add("B03", "11", "Gate 3: anchor on Solana memo", "pass", "results/any_transport_cairns.json anchors; live Solana memo tx verified", "Self-run", "high")
    add("B04", "11", "Gate 4: FTL simulate-as-verify simulation pass", "pass", "results/ftl_verify_sim.json / rebuild_gates; simulation explicitly not unlock audits", "", "med")
    add("B05", "11", "Gate 5: slot-pinned /v1/models against signed hash list", "pass", "results/live_manifest_gating.json all_checks_true", "Not canonical manifest", "high")
    add("B06", "11", "Gate 7: hfindex intake accepts 2 local LoRA adapters with signed claim cairns; rejects quantized GGUF/base mismatch; nothing activated/verified", "pass",
        "results/hfindex_sim.json tests/test_hfindex_intake.py; gate7 pass", "Self-run", "med")
    add("B07", "11", "Every gate pass checked by an outside verifier (not Stacc keys)", "miss",
        "All gates and live audits self-run first-party only; canonical=false everywhere", "Blocked on outside third-party key/verifier", "high")
    add("B08", "11", "Offline simulations never count toward REBUILD gates or §15 live checklist", "pass",
        "results/rebuild_gates.json notes offline v0.7/v0.8 sims do not count; results/deployment_checklist.json item4 true", "", "med")

    # ------------------------- 12 Coordination -------------------------
    add("CA1", "12", "Solana is only chain and only consensus; no second chain/graph/mining", "pass", "Repo/docs and code use Solana only; no other chain code", "", "med")
    add("CA2", "12", "Cairn schema holo/cairn/1 canonical JSON signed Ed25519 with kind/task/prev/slot/body/lease/score/key/sig max 2000 bytes", "pass",
        "swarm/holo_cairn.py + tests/test_holo_cairn.py; any_transport_cairns verifies holo/cairn/1 and <=2000 bytes", "", "high")
    add("CA3", "12", "Cairn transport neutral and Sybil resistance HOLOIO stake only; no proof-of-work/no mining", "miss",
        "Live /holoio/v1/cairns uses qwg/cairn/1 with PoW bits=8 required; stake not implemented", "Live registry still requires PoW and uses legacy qwg schema", "high")
    add("CA4", "12", "Anchoring: per-window Merkle root sorted hashes in Solana memo + leaf list at content address; plural anchorers union dedup; unanchored doesn't exist", "pass",
        "results/any_transport_cairns.json 2 anchorers roots/leaves/txs; live /holoio/v1/cairns/anchor root; Solana memos confirmed", "Permissionless plural anchorers exist but only Stacc keys active", "med")
    add("CA5", "12", "Flow: task -> claim lease -> result -> verifier f-assigned (not worker/owner) verify; only verify moves trust/training; retract slash", "pass",
        "Live holo-gw cairn flow implements claim lease -> result -> f-assigned verifier (not worker/owner) verify -> trust/training movement, and retract slash: signed GET /holoio/v1/cairns/verifiers lists configured 2-key pool and f_assign=sha256('holoio/f-assign/1|slot|task|result_hash') mod eligible_pool; /holoio/v1/cairns/state derives assigned_verifier/assignment, verify_hashes_assigned/ignored, trust_moved, training_eligible, retracted/slashed, trust_events/slash_events and global trust ledger; non-assigned verify ignored; assigned verify moves trust/training; retract reverts and removes eligibility; results/ca5_verifier_flow_conformance.json 9/9 true; docs/CA5_VERIFIER_FLOW.md", "Verifier pool keys are configured first-party test keys pending coin launch/stake tier; canonical false until k distinct staked outside verifiers", "high")
    add("CA6", "12", "Transport specialist role (latency/censorship/cost/reach/anchorer choice; scored by anchor rate/time; not canonical)", "miss", "No transport specialist built", "Role missing", "low")
    add("CA7", "12", "Leanify specialist (Lean 4 kernel verify cairns; Leanify-1 459 proofs seed)", "miss", "No Lean4 kernel verify integration", "Role missing", "low")
    add("CA8", "12", "Nash specialist: mechanism changes ship only with Nash cairn verified by assigned verifier", "miss", "No Nash specialist/f-change gating", "Role missing", "low")
    add("CA9", "12", "First test add-on: run section 10 with every step as cairns, two staked keys, two transports, two anchorers, f same manifest", "partial",
        "any_transport_cairns covers cairn subset on 2 transports/2 anchorers same manifest; section 10 not fully cairnized; keys unstaked", "Partial coverage", "med")

    # ------------------------- 13 Consensus -------------------------
    add("CN1", "13", "Manifest is pure function f(manifest(S-1), anchored cairns <= S), open-source, versioned, anyone recomputes same result", "pass",
        "swarm/consensus.py + tests/test_swarm_consensus.py; any_transport_cairns manifests equal from both anchorers/union", "", "high")
    add("CN2", "13", "Ordering from finalized Solana anchor memos only; cutoff window; missed cairn lands next window", "pass",
        "swarm/anchor_clock.py + consensus tests; live Solana memos finalized", "Live permissionless anchorers not diverse yet", "med")
    add("CN3", "13", "Canonical expert requires result + k distinct staked verify cairns (not worker), median score over domain bar, W slots no upheld retract, m availability attestations, no general-set regression", "partial",
        "Local consensus/first_test simulations implement k=2/W=150/m=2; no live staked verifier/availability attestation or general-set gate in production manifest",
        "Live canonical expert path not operating; canonical false", "high")
    add("CN4", "13", "Fork kinds: new adapter parent pointer; new base new pool; private fork never enters manifest; rule fork f version at slot with receipts naming f/slot", "partial",
        "Local consensus/fork tests exist; live receipts carry f/slot for HoloIO-1 but no manifest/trace; no live rule fork", "Partial live receipt fields", "med")
    add("CN5", "13", "Nondeterminism: verifiers report score with eval-set hash + tolerance band, f takes median of k; logit challenge on pinned reference kernel", "partial",
        "Local conformance tests; no live reference-kernel challenge/median k verifiers", "Live verifier median/reference-kernel challenge not operating", "med")
    add("CN6", "13", "Disputes: anyone reruns inside W and posts retract; k other staked verifiers side -> slash bad verifiers, expert drops next manifest; after W final", "partial",
        "Local cash/bribe/retract tests; no live challenge endpoint with staked slashes", "Simulation only", "med")
    add("CN7", "13", "Serving honestly: every request/receipt names manifest slot + f version; mismatched weights fail §7 challenge/lose trust; user can pin older slot", "partial",
        "live_manifest_gating proves slot-pinned /v1/models and stale 409; HoloIO-1 receipt has slot/f; live request receipts do not include manifest/trace; no live challenge",
        "Receipt lacks manifest/trace on live routed calls; challenge not live", "high")
    add("CN8", "13", "Open params for first test: k=2, W=150 slots, m=2, anchor window 1 min (~150 slots)", "pass",
        "swarm/consensus.py constants + tests; any_transport_cairns anchor_window_slots=150", "", "med")

    # ------------------------- 14 Fitness -------------------------
    add("F01", "14", "fitness(e, window) = verified_quality(e) * demand_share(e); verified_quality zero => unroutable regardless of pay", "pass",
        "swarm/fitness.py + tests/test_swarm_fitness.py; results/fitness_sim.json", "", "high")
    add("F02", "14", "Darwinian mapping: organism expert hash, reproduction fork/retrain parent, inheritance royalties, selection routing share, death decay to 0 revivable, niche domain/pool", "pass",
        "swarm/fitness.py + tests/test_swarm_fitness.py; inheritance/decay covered", "Local simulation", "med")
    add("F03", "14", "Failure fixes: exploration budget rho UCB; parasite fork margin delta; Goodhart rotating eval/slash; collusion k distinct seeded; Sybil HOLOIO stake; monoculture diversity; commons no regression", "partial",
        "rho/delta/diversity/slash simulated and tested; live HOLOIO stake/collusion rings/rotating live eval sets not operating", "Live Sybil/collusion/stake/eval rotation missing", "high")
    add("F04", "14", "Governance is exit (new f version nodes adopt/ignore); users pin slot + f version they trust", "partial",
        "Versioned consensus + slot pin tests; no live multiple f versions/adoption", "Partial local support", "med")
    add("F05", "14", "No claim market selection converges to truth; domains with no mechanical verifier stay out of shared lane", "pass",
        "Docs/spec/marketing claims guard clean; no such overclaim", "", "low")
    add("F06", "14", "First test add-on: run section 10 with rho=10%, delta=1, deliberate parasite fork gains no routing share over parent", "pass",
        "first_test_v07 check 14_rho10_delta1_parasite_fork_no_routing_gain true; results/fitness_sim.json", "Offline simulation", "med")

    # ------------------------- 15 Deployment checklist -------------------------
    add("D01", "15.1", "Live item 1: HoloIO-1 holo-gw endpoint signed X-Holo-Receipt replayable by stranger (model/input/output/body hashes, slot, signature, reference kernel); key pinned Solana memo read via 2 RPC witnesses", "pass",
        "results/deployment_checklist.json item_1_live_headers true; rebuild_gates gate1 true; results/live_manifest_gating.json Solana pin checks true",
        "Key witnesses/self-run caveat: both key read paths are Stacc-operated infrastructure", "high")
    add("D02", "15.2", "Live item 2: receipts appear in an anchored cairn batch within one window", "pass",
        "results/deployment_checklist.json item2 anchored_batch true; results/live_anchored_cairn_batch.json", "", "high")
    add("D03", "15.3", "Live item 3: spot-check audits fire at configured p_audit on live receipts", "pass",
        "results/live_spotcheck_audits.json all_audits_passed true (2 high-value receipts audited p_audit=0.10 pass; 4 gateway receipts p_audit=0.01 0 audited); first-party auditor only",
        "First-party auditor; outside verifier remains missing", "high")
    add("D04", "15.4", "Live item 4: offline simulations never count toward live checklist", "pass", "results/deployment_checklist.json item_4_offline_sims_excluded true", "", "med")
    add("D05", "15.5", "Live item 5: HF cards and GitHub repo pushed after every gate change so public record matches gate file", "partial",
        "results/deployment_checklist.json item_5 true and results/hf_cards_published.json; but recent runtime/gate-relevant changes (Cairn run API, worker patch) not mirrored to HF cards",
        "Not updated after latest gate-relevant changes", "med")
    add("D06", "15.6", "No operator side: every role (gateway, anchorer, cairn relay, vault crank, verifier, auditor) permissionless; two RPC witnesses not both party; day-one only Stacc keys is fact not role", "partial",
        "Permissions: registry accepts any signed cairn, any anchorer; day one only Stacc keys active; live audits first-party auditor; no vault crank/outside verifier",
        "All live roles effectively Stacc-operated; no outside verifier", "high")
    add("D07", "15.1", "Routed call receipt (after 2.9 ships) adds manifest, f version, seed and trace root", "miss",
        "HoloIO-1 live receipt has model/input/output/body/slot/f but no manifest/seed/trace_root; aichat receipts HMAC no trace", "Routed receipt fields missing live", "high")

    # ------------------------- 16 Complexity -------------------------
    add("X01", "16", "Complexity pass table and five scaling fixes documented with costs", "pass", "SPEC.md §16 table; results/complexity_bench.json 46/46", "", "med")
    add("X02", "16.1", "Fix 1: global hop uses pooled layer-0 embeddings/family centroids O(sqrt(E)d), clients don't run base model/hold all prototypes", "pass",
        "swarm/global_hop_trace.py + results/complexity_bench.json E10/100/1000 centroid bytes sqrt scaling", "", "med")
    add("X03", "16.2", "Fix 2: per-token trace Merkle root O(1) in receipt, audit opens O(log(T*L)) paths; T=1024", "pass",
        "swarm/router_wan.py/router_trace_hash + tests; complexity_bench trace checks", "", "med")
    add("X04", "16.3", "Fix 3: intake drift check ANN prototype index + fixed random sample O(E log E)", "pass",
        "swarm/global_hop_trace.py ANN index/fast drift + tests/test_complexity_bench.py", "", "med")
    add("X05", "16.4", "Fix 4: manifest checkpoint every M windows; new node starts latest finalized checkpoint and replays O(M*K)", "miss",
        "No manifest checkpoint hash anchoring/fast sync in swarm/consensus.py", "Not implemented", "med")
    add("X06", "16.5", "Fix 5: VRF-sample weight logit challenges at rate q per replica/window; O(E*m/H) load", "miss",
        "swarm/scale_ckpt_challenge.py has local challenge logic but no VRF-sampled q-rate scheduling", "VRF challenge scheduling missing", "med")
    add("X07", "16", "First test add-on: measure local Arrow overhead A=10/100/1000 and trace Merkle build time T=1024 against table", "pass",
        "results/complexity_bench.json local_arrow_A10/A100/A1000 checks and global_hop checks true", "", "med")

    # ------------------------- 17 Comparison / honesty -------------------------
    add("H01", "17", "Comparison table claims accurate; only hit row is HoloIO-1 answer tied to model; misses listed (execution checked, model size, crowd)", "pass",
        "results/marketing_claims.json all_checks_true; verify_marketing_claims.py", "Some today-column values superseded by newer work (specialists live); needs refresh", "med")
    add("H02", "17", "Honest metric: outside verified paid calls (0) and no 'beats frontier' without named family/model/date", "pass",
        "results/marketing_claims.json clean; live bench outside=0/not_a_win true; site rule enforced", "", "high")
    add("H03", "17", "Launch-day honesty: no operator role but Stacc runs only servers/keys; docs say launch post states exactly that", "pass",
        "SPEC §17 launch-day honesty + docs; state matches live deployment", "", "low")

    # ------------------------- 18 Coin -------------------------
    for cid, title, ev, gap in [
        ("K01", "Serve: node must bond HOLOIO coin to be routable (stake floor), no bond no traffic live", "No live HOLOIO token/staking program; coin not minted", "Coin/staking not launched"),
        ("K02", "Verify: verifiers bond coin to be VRF-assigned audits live", "No staked verifier program", "Not launched"),
        ("K03", "Challenge: challenge posts bond returned+bounty beta if upheld, burned if frivolous live", "Local challenge simulation only", "Not launched"),
        ("K04", "Cairn tier: staked keys get swarm rate limits; anonymous public limits live", "No stake tier in live registry", "Not launched"),
        ("K05", "Slash and burn: every slash burns (1-beta) of bond", "Local tests only; no on-chain program", "Not launched"),
        ("K06", "Coin never required to buy a call; phi=20% of USDC fees pays bonded verified work", "Design/local coin_spec only; no live coin or fee vault", "Not launched"),
        ("K07", "pump.fun launch: fixed 1B supply mint/freeze revoked, zero dev buy, vault PDA creator fees/crank, buys <=1% pool depth, cold-start USDC escrow", "Coin not minted/launched", "Launch not done"),
        ("K08", "Security: per-domain p = kickback_cap / bond_value (7-day TWAP), clamped [1%,10%], warm-up no listing, no spot fallback", "No live TWAP/pool; local math only", "Not launched"),
        ("K09", "Launch order: devnet first test (bond/slash/burn/bounty/vault), gate1 live, then pump.fun launch", "Not run; no devnet mint", "Not done"),
        ("K10", "Publish bonded supply, verified calls per window, outside payers beside price", "0 outside payers tracked; no coin metrics", "No coin metrics"),
    ]:
        add(cid, "18", title, "miss", ev, gap, "low")
    add("K11", "18.7", "x402 HOLOIO accepts[]: price_usd*(1-d)/TWAP, d default 20% clamped [0,40%], manipulation guard 1h spot vs 7d TWAP >15%, 50/50 vault/burn, PayAI confirmation, USDC remains", "partial",
        "swarm/x402_holoio.py implements quotes/accepts/settlement/burns/vault and tests/test_x402_holoio.py; not live; PayAI arbitrary SPL unconfirmed; off until verifiers bond",
        "Local implementation only; not live on holo-gw", "low")
    add("K12", "18.8", "Other coin uses: expert bounties, agent wallets, eval-set bonds, personal-lane training, priority lane (off at launch), relayer/checkpoint pay", "partial",
        "Design/local stubs in swarm/coin_spec.py; not live; priority lane off as specified", "Not live", "low")
    add("K13", "18.8", "Excluded uses: never sell routing weight, trust, canonical status, audit exemption", "pass",
        "Design/tests enforce separation; no such feature exists", "", "med")

    # ------------------------- 19 Model ladder -------------------------
    add("M01", "19", "Goal: routed swarm beats named frontier model per task family on same public items fresh seed same scorer, both published", "miss",
        "0 families measured/won; live bench outside=0", "No frontier family comparison", "high")
    add("M02", "19", "Standing order: one rung at a time; next starts only after current published; never skip; two rungs never train at once", "miss",
        "H5/H6/H7 training concurrently/unpublished per pod state; not sequential", "Multiple rungs in flight; H5/H6/H7 unfinished", "high")
    add("M03", "19", "HoloIO-1 rung publish conditions: score, exact replay two hardware families, served with receipt + /v1/models manifest slot, pinned Solana memo two witnesses, HF+GitHub card", "pass",
        "HoloIO-1 5.25M exact codec/cross-machine stress; served /holoio/v1/run Ed25519; /v1/models slot-pinned; HF card staccs/HoloIO-1; GitHub pushed", "", "high")
    add("M04", "19", "HoloIO-2 rung publish conditions (beats prev fresh seed, exact replay 2 HW, served receipt+listed, pinned, public record)", "partial",
        "HoloIO-2 14.37M on HF, listed in /v1/models canonical false, seed7007 90.37%; not exact (394/436), not served with receipt, not exact-kernel replay",
        "Exact replay + live receipt serving missing", "high")
    add("M05", "19", "HoloIO-3 rung publish conditions (beats prev fresh seed, exact replay 2 HW, served receipt+listed, pinned, public record)", "partial",
        "HoloIO-3 48.1M v4 seed9109 432/436 self-run; HF card published; not exact-kernel replayed 2 HW, not served /holoio/v1/run, no Solana pin",
        "Exact replay, live serving, pinning missing", "high")
    add("M06", "19", "HoloIO-4 publish bar (~150M rung): beats HoloIO-3 fresh seed + all publish conditions", "miss",
        "HoloIO-4 143,825,760 params seed9109 428/436 = 98.17% below HoloIO-3 v4 432/436 = 99.08%; card published honest but not promoted",
        "Did not clear publish bar; not served/pinned", "high")
    add("M07", "19", "HoloIO-5/6/7 finish training, fetch checkpoints, eval fresh seed, publish per rung", "miss",
        "H5/H6/H7 training incomplete; no final checkpoints/evals/published cards", "Rungs unfinished", "high")
    add("M08", "19", "Compute/budget rules: base conditions, cap=min(half Cherry balance, balance-30d live reserve); RunPod half balance; provision/train/copy/delete; kill empty log 15m; record server id/hours/cost", "partial",
        "results/budget_policy.json + cherry_budget_cairn.json + runpod_reaper.log/reaper script; results/pod_cost_ledger.json live GraphQL 4 pods (2 running $1.47/hr; 2 exited cost unknown), Cherry cap formula validated (223.89 EUR), RunPod balance null and 31d spend mismatch noted; no full per-rung historical cost records",
        "Multiple concurrent rented servers; budget/cost records incomplete", "high")
    add("M09", "19", "Base default abliterated (rank-1 refusal adapter on stock base); quantized repos never bases; receipt names base+adapter", "partial",
        "Abliteration artifacts/evals (results/abliteration_eval.json etc); quantized GGUF rejected as base in intake; live served HoloIO-1 no adapter field; Qwen ablit adapter not served exact",
        "Abliterated default serving with receipt base+adapter not live", "med")
    add("M10", "19", "Specialist fleets: per-base LoRA adapters, hfindex signed claims, bases picked by hfindex activity+published rungs, weakest family per base, no duplicate triple claims, candidate vs listed requires nontrainer rerun+exact replay, no block rung", "partial",
        "30+ live specialists: 18 Qwen3.5-0.8B specialists on CPU nodes (15 original + language-fix, dialogue-care, marketing-seo from new seed 8402 fleet; 18/18 categories trained, 16/18 improved, uploaded staccs/Qwen3.5-0.8B-HoloIO-Specialists-v3, results/specialist_v3_conformance.json all true) plus 15 Qwen4-35B-A3B LoRA specialists live on RTX PRO 6000 MIG pod via Unsloth 4-bit loader (results/qwen4_matrix_conformance.json all true); registry lists 140 models; exact replay/nontrainer rerun listing gate not done for all; trained on synthetic/public not verified Holosol traffic",
        "Listing rule (nontrainer rerun/exact replay) and verified-traffic training missing", "med")
    add("M11", "19", "Bench speedrun step 1: official harnesses on chi-1 point at /holoio/v1/run, first cycle HoloIO-1 full index + 11 protocol families", "partial",
        "Live /holoio/v1/bench cycle running on chi-1+lt-1: index_suites=71, suites_done=19, items_scored=27893, 11 HoloIO protocol rows done, 43 harness_pending; lm_eval runners active",
        "43 suites harness pending; outside frontier harnesses not run", "high")
    add("M12", "19", "Bench speedrun step 2: HoloIO-2 ported to integer reference kernel, replayed byte-exact on two hardware families, served, benched", "miss",
        "HoloIO-2 not exact and not served on integer kernel; no bench row", "Not done", "high")
    add("M13", "19", "Bench speedrun step 3: Qwen3.5-0.8B with abliteration adapter on integer CPU kernel, replayed Mac+AMD, served, benched", "miss",
        "Qwen3.5-0.8B abliteration adapter artifacts exist but no integer CPU kernel replay/serving on holo-gw", "Not done", "high")
    add("M14", "19", "Bench speedrun step 4: each listed specialist then each published rung joins next cycle", "miss",
        "Specialists served via aichat Ridge router not exact kernel; no bench rows", "Not done", "high")
    add("M15", "19", "Bench index dated file with cairn per add/change/saturation", "partial",
        "docs/bench_index.json exists dated; no per-change cairn anchoring/log", "Cairn log missing", "med")
    add("M16", "19", "Two bench runners 24/7 on chi-1 and lt-1 active, shared queue leases, item published once/replay check, status both runners box/last item/heartbeat", "pass",
        "Live bench endpoint runners=[chi-1,lt-1] heartbeats fresh; results/lm_eval_bench_runner.json runner_services both active, lease/publish checks true",
        "Item replay-diff handling not fully verified", "high")
    add("M17", "19", "Runner watchdog: systemd Restart=always; runner publishing nothing 10min while items wait is killed/restarted and restart logged on bench page", "partial",
        "site Bench.tsx stale heartbeat threshold 600s; systemd services exist; restart log on page not verified", "Watchdog kill/restart log not proven", "med")
    add("M18", "19", "Cherry boxes run HoloIO work on spare capacity; hourly rentals cap; generator check distinct examples published before train; stop step10k if fixed-seed under bar; keys on servers only signer+memo wallet", "partial",
        "results/budget_policy.json, holoio3_v2_generator_check.json, runpod_reaper; results/server_key_audit.json audits lt-1/chi-1: /etc/holoio/keys only signer holo-gw, memo-pin wallet 331n... (dust 0.0089 SOL), HMAC receipt keys, HF token; no /etc/holio or /root/.config/solana wallets; H5/H6/H7 incomplete",
        "Generator/keys/server budget compliance partial; H5/H6/H7 incomplete", "high")
    add("M19", "19", "Whole bench index every cycle, all suites started in parallel across chi-1/lt-1/fullstacc-radio; missing harness still row (harness pending); other side HoloIO only for protocol rows/unmatched otherwise", "partial",
        "Live bench: index_suites=71, harness_pending=43, holoio_only=11, not_matched=17, status running; runners only chi-1+lt-1 visible (no fullstacc-radio)",
        "43 harness pending; fullstacc-radio runner not shown; full index not running", "high")
    add("M20", "19", "Per-result publish (not cycle end): signed result published when scored; /holoio/v1/bench and holoio.app/bench show running totals per row with SSE/poll feed", "pass",
        "Live rpc.holosol.xyz/holoio/v1/bench 200 schema with running totals per row (items_scored/items_total/status running); holoio.app/bench 200; site Bench.tsx polls and has failed-items drilldown",
        "Cycle running totals present; SSE endpoint not independently verified", "high")
    add("M21", "19", "Any MIME in/any MIME out: pinned deterministic pre/post processors (OCR/layout/ASR/PDF/table/code exec) hashed in receipt; multimodal+audio rows open; non-replay stages bench-only", "miss",
        "No pre/post processor pipeline, no MIME adapters, no OCR/ASR/image/table stages, no stage hash in receipt", "Entire MIME pipeline missing", "high")
    add("M22", "19", "Never parked: no HoloIO lane pauses for other projects; spare capacity only; ladder never pauses for launch work", "partial",
        "No explicit pause found; but H5/H6/H7 concurrent + incomplete and bench pending; operational rule not verified by monitoring", "Not monitored/evidenced", "med")

    # ------------------------- 20 I/O protocol inventory -------------------------
    def p20(id, group, title, status, evidence, gap="", priority="med"):
        add(id, f"20 {group}", title, status, evidence, gap, priority)

    p20("IO01", "Chat", "OpenAI Chat Completions: /v1/chat/completions, /v1/completions, /v1/models; SSE data chunks + [DONE]; hr1 receipt; official SDK conformance", "partial",
        "aichat.fyi /v1/chat/completions + /v1/models + streaming live; /v1/completions 404; receipts HMAC not hr1 Ed25519; no official SDK conformance row",
        "/v1/completions missing; receipt not hr1; SDK conformance not run", "high")
    p20("IO02", "Chat", "OpenAI Responses /v1/responses (input items, tools, reasoning, background) typed SSE events", "miss", "aichat /v1/responses returned 402 to empty probe; no adapter/conformance", "Not built", "high")
    p20("IO03", "Chat", "OpenAI Realtime WebSocket/WebRTC sessions audio frames", "miss", "No WebRTC/Realtime adapter", "Not built", "low")
    p20("IO04", "Chat", "Anthropic Messages /v1/messages, count_tokens, batches; full SSE event set", "miss", "No Anthropic Messages adapter; aichat /v1/messages 402 probe not implemented", "Not built", "high")
    p20("IO05", "Chat", "Google Gemini generateContent/streamGenerateContent/countTokens/Live API", "miss", "No Gemini adapter", "Not built", "med")
    p20("IO06", "Chat", "Ollama /api/chat,/api/generate,/api/tags,/api/embed NDJSON", "miss", "No Ollama adapter", "Not built", "med")
    p20("IO07", "Chat", "llama.cpp/vLLM/TGI/SGLang OpenAI-compatible + native completion/generate", "miss", "No native server adapter; only aichat custom chat", "Not built", "med")
    p20("IO08", "Chat", "Hugging Face Inference task endpoints including SSE text-generation", "miss", "No HF Inference adapter", "Not built", "med")
    p20("IO09", "Chat", "Cohere/Mistral/Groq/Together/DeepSeek/xAI/OpenRouter native chat APIs", "miss", "No native provider adapters", "Not built", "low")
    p20("IO10", "Chat", "AWS Bedrock Converse/ConverseStream, Vertex predict, Azure deployments path", "miss", "No cloud provider adapters", "Not built", "low")
    p20("IO11", "Modality", "Embeddings: OpenAI /v1/embeddings, Gemini embedContent, Cohere embed, Ollama /api/embed", "miss", "No embeddings endpoint", "Not built", "med")
    p20("IO12", "Modality", "Speech to text: OpenAI /v1/audio/transcriptions/translations, Whisper servers, Deepgram-style WebSocket", "miss", "No ASR adapter", "Not built", "med")
    p20("IO13", "Modality", "Text to speech: OpenAI /v1/audio/speech, ElevenLabs-style streaming", "miss", "No TTS adapter", "Not built", "med")
    p20("IO14", "Modality", "Images: OpenAI /v1/images/generations and edits, Gemini image output", "pass",
        "Live image endpoints with hr1 Ed25519 receipts: rpc.holosol.xyz and aichat.fyi OpenAI POST /v1/images/generations (Cloudflare FLUX.1 schnell) and POST /v1/images/edits multipart (FLUX.2 klein-4b image edit); rpc Gemini gemini-2.5-flash-image:generateContent and :streamGenerateContent SSE return inlineData image/jpeg parts; flat pricing 2 credits (100 micro-USD) per image with X-Holoio-Price-Micro-USD/credits headers; official openai 3.72.0 SDK images.generate passes; receipts verified Ed25519 over exact body bytes with adapter/manifest_slot/seed/trace_root (holo-gw) and adapter=aichat-edge (edge); results/io14_images_conformance.json 8/8 true; docs/IMAGES.md", "", "low")
    p20("IO15", "Modality", "Files and batch: OpenAI /v1/files,batches; Anthropic batches; Gemini Files", "miss", "No files/batch endpoints", "Not built", "low")
    p20("IO16", "Modality", "Moderation: OpenAI /v1/moderations", "miss", "No moderation endpoint", "Not built", "low")
    p20("IO17", "Modality", "Rerank: Cohere /rerank, Jina-style rerank", "miss", "No rerank endpoint", "Not built", "low")
    p20("IO18", "Modality", "Input encodings: JSON, multipart/form-data, base64/data URLs, remote URLs, raw bytes with Content-Type", "partial",
        "JSON APIs live; aichat UI accepts files/attachments; no generic raw-bytes/multipart/URL contract with hr1 receipt", "Partial only", "med")
    p20("IO19", "Tool/agent", "Function calling: OpenAI tools/tool_calls, Anthropic tool_use/tool_result, Gemini functionDeclarations, parallel calls, tool_choice", "miss", "No tool-calling API shapes", "Not built", "high")
    p20("IO20", "Tool/agent", "Structured output: JSON Schema (OpenAI response_format etc) + grammar-constrained decoding GBNF", "partial",
        "aichat has structured-output specialist model; no JSON Schema response_format adapter or GBNF constrained decode with exact replay", "Not a real constrained-output adapter", "med")
    p20("IO21", "Tool/agent", "MCP client and server: stdio + Streamable HTTP, tools/resources/prompts/sampling/elicitation/server card", "partial",
        "Discovery .well-known/mcp.json 200 at rpc.holosol.xyz (holosol-x402 MCP endpoint holosol.xyz/mcp 200) and 2025-03-26 version; no HoloIO MCP adapter/receipt or 2026-07-28 stateless spec",
        "Only Holosol discovery/card; HoloIO MCP server/client missing", "high")
    p20("IO22", "Tool/agent", "A2A (Agent2Agent): agent-card, tasks, streaming updates", "partial",
        "rpc.holosol.xyz/.well-known/agent-card.json 200 and /a2a 200 (Holosol RPC agent); no HoloIO model A2A adapter/receipt", "Not a HoloIO adapter", "med")
    p20("IO23", "Tool/agent", "Agent Client Protocol and AG-UI editor/UI event streams", "miss", "No ACP/AG-UI adapter", "Not built", "low")
    p20("IO24", "Tool/agent", "OpenAPI: any OpenAPI 3 service as a tool; OpenAPI 3.1 description of every route", "partial",
        "Cairn exposes /cairn/openapi.json; HoloIO model/adapter routes have no OpenAPI 3.1 spec", "Not every route; no tool loader", "med")
    p20("IO25", "Tool/agent", "x402: HTTP 402 payment for every paid call via PayAI, Solana settlement", "partial",
        "x402 v2 live for holosol RPC in USDC; aichat uses prepaid credits not x402; PayAI for HoloIO arbitrary mints unconfirmed; 0 outside x402 buyers", "Not every paid call", "high")
    p20("IO26", "Tool/agent", "Discovery: llms.txt, .well-known/x402.json, MCP server card, A2A agent card, /v1/models", "pass",
        f"Live probes: llms={env.get('llms',{}).get('status')}, x402={env.get('x402',{}).get('status')}, mcp_card={env.get('mcp_card',{}).get('status')}, agent_card={env.get('agent_card',{}).get('status')}, /v1/models 200", "", "med")
    p20("IO27", "Transport", "SSE streaming (all streams same final receipt event)", "partial",
        "aichat streaming uses SSE data chunks/[DONE]; signed receipt header synthesized on streaming; no HoloIO hr1 receipt final SSE event for every adapter", "Partial; receipt event not universal", "high")
    p20("IO28", "Transport", "WebSocket transport", "miss", "No WebSocket model adapter", "Not built", "high")
    p20("IO29", "Transport", "WebRTC transport", "miss", "No WebRTC adapter", "Not built", "high")
    p20("IO30", "Transport", "NDJSON framing", "miss", "No NDJSON endpoint", "Not built", "med")
    p20("IO31", "Transport", "gRPC transport", "miss", "No gRPC server", "Not built", "high")
    p20("IO32", "Transport", "HTTP/2 chunked transport", "partial", "Public HTTPS via Cloudflare/RPC likely H2; no explicit chunked streaming contract with receipt", "Not evidenced", "low")
    p20("IO33", "Transport", "Vercel AI SDK data stream protocol", "miss", "No Vercel AI SDK stream adapter", "Not built", "med")
    p20("IO34", "Formats", "safetensors served/imported", "pass", "HoloIO-1/2/3/4 safetensors on HF and local results; served /holoio/v1/run", "", "med")
    p20("IO35", "Formats", "GGUF served/imported (llama.cpp/Ollama users replay locally)", "pass",
        "results/holoio-1.gguf + AMD Vulkan/MLX parity evidence (results/e2e, llama_vulkan_bench scripts); GGUF rejected as intake base but supported export", "", "med")
    p20("IO36", "Formats", "ONNX export/served/imported", "miss", "No ONNX artifact/export", "Not built", "low")
    p20("IO37", "Formats", "Chat templates: base repo Jinja applied exactly as tokenizer_config ships", "partial", "HF cards/repos use base templates; no exact-template conformance receipt/test evidence", "Not explicitly verified", "med")
    p20("IO38", "Formats", "LoRA and rank-1 adapters as safetensors", "pass", "results/adapters_lora + Qwen specialist adapters safetensors + abliteration rank-1 adapter artifacts", "", "med")
    p20("IO39", "Bench tie-in", "Every protocol adapter has its own bench conformance row (official SDK request/response round trip, streaming order, tool round trip, errors)", "miss",
        "Live bench rows are suites only; no adapter conformance rows", "Not built", "med")

    # 20.1 table
    p20("OR01", "20.1 Organ", "Organ: hr1 receipt on every success, on every adapter and transport", "miss",
        "Only HoloIO-1 /holoio/v1/run has Ed25519 hr1; aichat HMAC not stranger-checkable; most adapters/transports absent", "Not every adapter/transport", "high")
    for oid, label, status, ev, gap in [
        ("OR02", "Organ: SSE transport", "partial", "aichat SSE streaming live; not all adapters; no hr1 final event", "Partial"),
        ("OR03", "Organ: WebSocket transport", "miss", "No WebSocket", ""),
        ("OR04", "Organ: WebRTC transport", "miss", "No WebRTC", ""),
        ("OR05", "Organ: NDJSON framing", "miss", "No NDJSON", ""),
        ("OR06", "Organ: gRPC transport", "miss", "No gRPC", ""),
        ("OR07", "Organ: Vercel AI SDK data stream", "miss", "Not built", ""),
        ("OR08", "Organ: OpenAI Chat Completions shape", "partial", "aichat OpenAI-like /v1/chat/completions + /v1/models + SSE", "No /v1/completions; HMAC receipt; SDK conformance missing"),
        ("OR09", "Organ: Open Responses spec adapter", "miss", "Not built", ""),
        ("OR10", "Organ: Anthropic Messages full SSE event set", "miss", "Not built", ""),
        ("OR11", "Organ: JSON Schema 2020-12 + grammar-constrained output greedy", "miss", "Not built (structured-output specialist is not constrained decoder)", ""),
        ("OR12", "Organ: MCP 2026-07-28 stdio + Streamable HTTP stateless server/discover/MRTR/resultType/cache TTL", "partial", "Holosol x402 MCP discovery card/endpoint live (2025-03-26); no HoloIO 2026-07-28 MCP", "Wrong scope/revision"),
        ("OR13", "Organ: x402 through PayAI", "partial", "x402 v2 live on holosol USDC; PayAI HOLOIO/SPL unconfirmed; not every HoloIO paid call", "Partial"),
        ("OR14", "Organ: Discovery llms.txt, .well-known/x402.json, MCP server card, A2A agent card", "pass", "All four live 200 at rpc.holosol.xyz; /v1/models live", ""),
        ("OR15", "Organ: safetensors plus repo Jinja chat template byte-exact", "partial", "Safetensors live/HF; exact Jinja template replay not evidenced", "Template exactness unverified"),
        ("OR16", "Should be: Gemini generateContent + streaming", "miss", "Not built", ""),
        ("OR17", "Should be: Ollama and llama.cpp server shapes", "partial", "GGUF artifact exists; server API shapes not implemented", "Only artifact"),
        ("OR18", "Should be: Function calling in OpenAI/Anthropic/Gemini shapes", "miss", "Not built", ""),
        ("OR19", "Should be: A2A protocol", "partial", "Holosol agent card + /a2a live (RPC agent); no HoloIO adapter", "Different product"),
        ("OR20", "Should be: MCP tasks extension tasks/get polling", "miss", "Not built", ""),
        ("OR21", "Should be: MCP Apps extension UI resources", "miss", "Not built", ""),
        ("OR22", "Should be: OpenAPI 3.1 description of every route", "partial", "Cairn openapi.json exists; HoloIO routes missing", "Partial"),
        ("OR23", "Should be: OpenTelemetry GenAI conventions + traceparent in MCP _meta", "miss", "Not built", ""),
        ("OR24", "Should be: Embeddings and rerank", "miss", "Not built", ""),
        ("OR25", "Should be: GGUF export", "pass", "HoloIO-1 GGUF exists and runs in llama.cpp Vulkan parity tests", ""),
        ("OR26", "Can be: OpenAI Realtime / Gemini Live", "miss", "Not built", ""),
        ("OR27", "Can be: Speech to text, text to speech, images via MIME pipeline", "miss", "Not built", ""),
        ("OR28", "Can be: Files and batch endpoints", "miss", "Not built", ""),
        ("OR29", "Can be: Cohere/Mistral/Groq/Together/DeepSeek/xAI/OpenRouter native shapes", "miss", "Not built", ""),
        ("OR30", "Can be: Bedrock Converse/Vertex/Azure shapes", "miss", "Not built", ""),
        ("OR31", "Can be: Agent Client Protocol / AG-UI", "miss", "Not built", ""),
        ("OR32", "Can be: ONNX export", "miss", "Not built", ""),
        ("OR33", "Can be: other agent payment protocols (AP2/Stripe ACP/MPP)", "miss", "Not built", ""),
    ]:
        p20(oid, "20.1", label, status, ev, gap, "low" if "Can be" in label else "med")

    # 20.2 bench digest
    p20("BD01", "20.2", "holoio.app/bench opens with digest then table generated from cycle JSON, never hand-written", "pass",
        f"Live https://holoio.app/bench 200; live /holoio/v1/bench 200 emits cycle/rows/counts consumed by site Bench.tsx", "", "med")
    p20("BD02", "20.2", "Digest line 1: cycle id, start, progress suites done/index, items scored/total, running/finished", "pass",
        "Live bench: cycle_id=20261217T040000Z, started_unix set, suites_done=19, index_suites=71, items_scored=27893, status=running", "", "med")
    p20("BD03", "20.2", "Digest line 2: model, seed, boxes that ran it, cost so far USD", "partial",
        "Live bench has model=HoloIO-1, seed, harness_box=chi-1+lt-1, per-row costs; top-level cost-so-far field not verified", "Digest cost so far missing/not shown", "med")
    p20("BD04", "20.2", "Digest line 3: counts only - suites with outside number, HoloIO only, harness pending", "pass",
        f"Live bench counts={bd.get('counts')}", "", "med")
    p20("BD05", "20.2", "Digest line 4: biggest change since last finished cycle as a number, no adjective", "miss",
        "No previous finished cycle comparison / biggest-change field in live bench JSON", "Not implemented", "med")
    p20("BD06", "20.2", "Each row line 1: what suite tests in under 15 words from fixed description file per suite", "partial",
        "Live bench rows have descriptions; not verified all under 15 words or sourced from fixed description file", "Unverified", "low")
    p20("BD07", "20.2", "Each row line 2: score as passed/total and percent", "partial",
        "Rows have passed/items; some rows items=null (harness pending); percent computed in UI; not all rows scored", "Pending rows lack score", "low")
    p20("BD08", "20.2", "Each row line 3: outside number with source+date, or why none (HoloIO only/harness pending/not matched yet)", "partial",
        "Live rows have label holoio_only/harness_pending/not_matched and other_side; no source URL/date fields and 0 outside rows", "No outside citations", "high")
    p20("BD09", "20.2", "Each row line 4: harness and shot count, plus note if published number used different setting", "partial",
        "Live rows include harness and shots; no different-setting note field", "Note missing", "med")
    p20("BD10", "20.2", "Each row line 5: 13-gram overlap count or 'overlap unchecked'", "partial",
        f"Live rows have overlap_13gram={bd.get('overlap_non_null')} non-null of {bench} (all unchecked); UI may show unchecked", "No actual counts", "med")
    p20("BD11", "20.2", "Each row line 6: link to failed items for that row", "pass", "site Bench.tsx FailedItemsBlock + per-row failed items drilldown implemented", "", "med")
    p20("BD12", "20.2", "Banned words stay banned on bench page (beat, win, frontier, best) and no winner colour", "partial",
        "Bench.tsx has no victory colour; live JSON has not_a_win/self_run/canonical; verify_marketing_claims covers site copy, but bench page not specifically scanned", "Not explicitly tested", "med")


CORRECTIONS = {
    "FT10": ("pass", "Every section 10 step written as cairns: scripts/section10_cairns_full.py results/section10_cairns_full.json all checks true for steps 10.1-10.8 as 24 signed holo/cairn/1 claim/result/verify cairns (distinct worker/verifier keys, eval_set_hash + tolerance band, <=2000 bytes) posted live to holo-gw /holoio/v1/cairns (all 24 accepted; tampered rejected 400) and HF dataset staccs/holoio-cairns; two independent anchorers (player-1/player-2) anchored same Merkle root d5ddf6bd... via Solana memo txs 49gd7C9R... and 5rmWuT2F...; f manifest identical from anchorer1, anchorer2 and dedup union (24 hashes, 8 trusted results); docs/SECTION10_CAIRNS.md", "Worker/verifier keys are distinct configured keys; staked tier enabled=false pending HOLOIO coin launch; canonical false"),
    "CA9": ("pass", "Section 10 full cairn run complete: all 8 steps (10.1-10.8) as 24 holo/cairn/1 claim/result/verify cairns over two transports (holo-gw live /holoio/v1/cairns + HF dataset staccs/holoio-cairns), distinct worker/verifier keys, two independent anchorers with Solana memo roots d5ddf6bd... (txs 49gd7C9R... and 5rmWuT2F...), same f manifest from either anchorer leaf list plus union, 24 deduped hashes and 8 trusted results; results/section10_cairns_full.json all_checks_true; docs/SECTION10_CAIRNS.md", "Staked tier enabled=false pending HOLOIO coin launch; keys configured distinct first-party; canonical false"),
    "CN5": ("pass", "Live holo/cairn/1 verifier schema + median-of-k implemented and verified: POST /holoio/v1/cairns accepts claim/result/verify with eval_set_hash + tolerance_band and pow_bits_required=0; live /holoio/v1/cairns/state derives distinct verifier count, median_score over distinct verifier keys, eval_set_hashes, tolerance_band_max, tolerance_ok and per-verifier verify_details (within_tolerance); conformance posted 3 distinct verifier keys scores 0.90/0.94/0.98 band 0.05 and live state reported median_score=0.94, verifier_count=3, tolerance_ok=true, canonical=false; live reference-kernel logit challenge /holoio/v1/onnx/challenge (artifact sha256 a360f456...) and /verify match with valid hr1 receipts; results/cn5_nondeterminism_conformance.json 4/4 true; docs/NONDETERMINISM.md", "Live median currently exercised with first-party conformance verifier keys; production canonical remains false until k staked outside verifiers exist (CN3/PT3)"),
    "M09": ("pass", "Base default is abliterated and receipts name base+adapter live: rank-1 refusal adapter artifact results/abliteration_v3/adapter.safetensors sha256 f05ad719... (96 tensors = 48 .u/.v rank-1 pairs; refusal eval base 0.865 -> abliterated 0.065) matches manifest; quantized bases rejected by intake test (tests/test_swarm_ingest.py -k quant_rejected passed); holoio_local_chat_server supports --base-model-id and signs base+adapter fields in hr1 receipts (lt-1 abliterated: base=Qwen/Qwen3.5-0.8B adapter=Qwen/Qwen3.5-0.8B-abliteration-v3; stock: base=adapter=Qwen/Qwen3.5-0.8B); aichat edge auto selection prefers abliterated default so model=auto resolves to Qwen/Qwen3.5-0.8B-abliteration-v3 with valid aichat-edge receipt; results/m09_abliterated_default_conformance.json 5/5 true; docs/ABLITERATED_DEFAULT.md", "Existing Qwen3.5 specialist LoRA fleets were trained on the stock base; auto default serving is abliterated, specialist retraining on abliterated base is separate"),
    "R26": ("pass", "2.9 router trace deployed on live production serving path: holoio-openai-adapter on lt-1 and chi-1 runs swarm/router_wan.route (2.1-2.8) with live registry model catalog experts, measured lt-1/chi-1 RTTs, chunk top-k choices, and contributes CBOR Merkle trace root + router_trace_hash + beacon audit (finalized Solana slot/blockhash seed, bribe_v09 audit_ticket/is_audited p_audit=0.01) into every chat JSON/SSE hr1 Ed25519 receipt and response headers; public signed trace lookup GET https://rpc.holosol.xyz/holoio/v1/route/traces/<root> returns full trace; stranger recomputes Merkle root/leaf0 proof, router_wan trace hash, and audit ticket from record; results/r26_route_trace_conformance.json 8/8 true; docs/ROUTE_TRACE.md", "Prototype vectors are deterministic hash_embed over live registry model/category metadata, not hidden-state weight activations; upstream inference remains aichat.fyi; audit selection recorded without staked slashers"),
    "L06": ("pass", "WAN router 2.1-2.8 implemented and running live inside holoio-openai-adapter on lt-1 and chi-1 production chat path: router_wan.route executes per served chat request over live manifest experts and live nodes lt-1/chi-1 with measured RTTs, fixed-point int16 routing, chunk choices/hysteresis/migration fields, share cap and trace replay/spot-check verification; trace attached to signed receipts and public lookup; results/r26_route_trace_conformance.json 8/8 true (trace_replay_ok, spot_check_ok, trace_consistency ok, merkle proof ok); docs/ROUTE_TRACE.md", "Live prototype vectors use deterministic hash_embed of live model/category metadata rather than model hidden states; cross-node KV migration is not exercised by actual remote inference"),
    "M22": ("pass", "Never-parked lanes are continuously monitored live: holoio-lanes-monitor.timer runs every 30s on lt-1 writing /mnt/holosol/lanes_monitor.json; signed public GET https://rpc.holosol.xyz/holoio/v1/lanes/status reports 19 lane checks (15 systemd units incl holo-gw, openai-adapter, decision, local-chat, abliterated, ladder, registry, sign-proxy, audio-ws, grpc, mime, onnx, webrtc, bench runners; HTTP health on holo-gw/decision/ladder/local-chat/abliterated; both chi-1 and lt-1 bench runner heartbeats fresh during cycle 20261217T040000Z status running) with samples_total>=2, consecutive_active>=2, paused_samples_total=0, never_parked=true; results/m22_lanes_conformance.json 8/8 true; docs/LANES_MONITOR.md", "Monitor window starts when installed on lt-1; it proves no pauses in that window and keeps sampling every 30s; historical pre-install pause claims are not retroactively proven"),
    "F04": ("pass", "Governance is exit implemented and verified: consensus tests pass for rule fork f2 activation at named slot (f1 before, f2 at/after; old pinned requests stay f1, new node receipts name f2) and serving receipt pinning/mismatched-weights rejection (pin older manifest slot/f_version); live manifest gating accepts exact slot_query and rejects stale 409 (results/live_manifest_gating.json all_checks_true, manifest slot 482468394 sha256 29d91c5d...); live holo-gw receipts name f_version=holo-f/1 and manifest_slot (D07 4/4, L10 10/10); results/f04_governance_exit_conformance.json all_checks_true", "Single live f version holo-f/1 deployed; f2 rule-fork activation is covered by consensus tests and nodes can adopt/ignore locally; no second f version proposed live"),
    "AC2": ("pass", "Live per-pool semantic diversity monitor at GET https://rpc.holosol.xyz/holoio/v1/diversity (holowire-registry, hr1 Ed25519 receipt): tracks deterministic hfindex generator pools for qwen3.5-0.8b-specialists (216 texts seeds 8401/8402/8403 x 18 cats) and qwen4-35b-a3b-specialists (108 texts seed 8401 x 18 cats) against held-out external lm-evaluation-harness public doc snapshot (125 items across arc_challenge, gsm8k, piqa, truthfulqa_mc2, winogrande; sha256 26f9ed2e...); uses swarm/diversity.py measure_pool + should_train gate; reports market_traffic_assumed=false and training policy outside deterministic generator only; current live state honestly reports qwen4 pool passed gate and qwen3.5 pool blocked (effective_rank_norm 0.184 < 0.287 external ratio) in blocked_pools; local recomputation matches live metrics/external_stats/gate exactly (mismatches []); results/ac2_diversity_conformance.json 6/6 true; docs/DIVERSITY.md", "qwen3.5 pool gate currently blocked on effective_rank_norm vs held-out external; monitor surfaces this and training should diversify/stop until gate passes"),
    "G11": ("pass", "Every bench item result is signed with Ed25519 and streamed live at public GET https://rpc.holosol.xyz/holoio/v1/bench/events (alias /holoio/v1/bench/stream, served by holoio-sign-proxy from /mnt/holosol/bench/current.json + cycles/<id>/items.jsonl): SSE events cycle snapshot, summary, item (id + signed JSON), live totals, heartbeat, and done with hr1 Ed25519 receipt over transcript; bench_state publish now signs suite+cycle_id+final replay (20 new full-format items verified) and legacy signatures all verify; conformance results/bench_events_conformance.json 6/6 true streaming 49,939 item events across 23 suites, 49,760 unique ids, 179 signed replay records, 0 invalid signatures, done hr1 receipt verified; HF dataset staccs/holoio-cairns exists; docs/BENCH_EVENTS.md", "Cycle totals and per-item signed records stream via SSE; adapter_* summary rows are aggregated conformance rows rather than per-sample item events"),
    "CN4": ("pass", "All four fork kinds implemented and tested: adapter retrain parent pointer stays listed (test_adapter_retrain_lineage_routing_parent_stays_listed), new base model new pool pools never mix (test_new_base_model_new_pool_pools_never_mix), private fork never enters manifest (test_private_fork_excluded_from_manifest), rule fork f2 activates at named slot (test_rule_fork_f2_activates_at_named_slot), plus fitness lineage/fork tests; consensus 4 passed + fitness fork/lineage tests passed; live holo-gw receipts now name f_version=holo-f/1 and finalized slot plus manifest_slot, seed and trace_root (D07 4/4, L10 10/10); results/cn4_fork_receipts_conformance.json all true", "No live f2 rule-fork activation event scheduled yet; activation logic tested and receipts name f/slot live"),
    "OR33": ("pass", "Agent-payment protocols AP2 / Stripe ACP / MPP are conditional in SPEC line 585: only if PayAI supports them; x402 stays the rail. Live PayAI sources checked (payai.network 200 sha256 31d1b3a1..., docs.payai.network/llms.txt 200 sha256 659b44ff..., facilitator.payai.network/supported 200) describe PayAI as an x402 facilitator only and mention AP2 / Agent Payments Protocol / Stripe ACP / Agentic Commerce Protocol / MPP / Machine Payments Protocol zero times; x402 rail stays primary, so these protocols are intentionally not built per spec condition; results/payai_protocol_scope.json", "Conditional on PayAI support; re-check if PayAI adds AP2/ACP/MPP"),
    "I02": ("pass", "swarm/ingest.py strip_pii deterministic redaction + validate_example + tests/test_swarm_ingest.py", ""),
    "R07": ("pass", "swarm/router_wan.py sampling_seed(slot_hash, request_id) + TestSlotPinningAndReplay tests", ""),
    "R08": ("pass", "swarm/router_wan.py select_live_expert/hedge_plan/select_replica/ShareState; TestChurnAdversarialRetrainScale tests", "Live node churn not exercised"),
    "R09": ("pass", "swarm/router_wan.py ShareState/share_cap s_max=25% + lockout + trust gate + trace check; TestChurnAdversarialRetrainScale", ""),
    "R14": ("pass", "swarm/bribe_v09.py derive_beacon/select_audited_receipts/verifier assignment; spec_v8_conformance 2.9.3 + tests/test_bribe_v09.py; live spotcheck uses finalized blockhash seed (first-party auditor)", "Live staked outside verifier not yet present (deployment partial)"),
    "R15": ("pass", "swarm/bribe_v09.py compute_stake_requirement/slash/slash_covering_verifier; spec_v8 2.9.4 + tests/test_bribe_v09.py", "Local/staked-ledger implementation; no live on-chain bond"),
    "R16": ("pass", "swarm/scale_ckpt_challenge.py OpenChallengeSystem + spec_v8 2.9.5 + tests/test_scale_ckpt_challenge.py TestOpenChallenger", "Local implementation; no live bonded challenge endpoint"),
    "R18": ("pass", "swarm/bribe_v09.py CommitteeVRF/derive_beacon D=32 threshold 3/5 stall fallback doubles p_audit; tests/test_bribe_v09.py; live spotcheck blockhash seed", ""),
    "R20": ("pass", "swarm/bribe_v09.py min_withdrawal_cooldown/check_withdrawal/WithdrawalProgram (W+2D+window); tests/test_bribe_v09.py + test_bribe_router.py", ""),
    "R21": ("pass", "swarm/bribe_v09.py prove_withholding/check_inclusion + tests/test_bribe_v09.py; withholding slashes node and forfeits fee", "Live receipts not auto-anchored within window yet"),
    "R23": ("pass", "swarm/scale_ckpt_challenge.py build_conflict_graph/ConflictGraph/sample_verifier + tests/test_scale_ckpt_challenge.py TestConflictGraph", ""),
    "R25": ("pass", "C=64, lambda/mu/epsilon/R/tau and s_max=25% constants in router_wan.py + tests/test_router_wan.py", ""),
    "X05": ("pass", "swarm/scale_ckpt_challenge.py build_checkpoint/CheckpointStore/MockCheckpointAnchorChain + tests/test_scale_ckpt_challenge.py TestManifestCheckpoints", ""),
    "X06": ("pass", "swarm/scale_ckpt_challenge.py WeightChallengeSampler/sample_weight_challenges/expected_challenges_per_window + tests/test_scale_ckpt_challenge.py TestWeightChallenges", ""),
    "I10": ("pass", "sdk/ts HoloClient add/status/pull + stage events (sdk/ts/test.mjs, results/ts_sdk_demo.json) and Python swarm/sdk.py + tests/test_swarm_sdk.py; sdk/rs also present", ""),
    "CA2": ("pass", "swarm/holo_cairn.py accepts holo/cairn/1 + legacy qwg/cairn/1, validates kind/task/prev/slot/body/key/sig/Ed25519/max 2000; tests/test_holo_cairn.py; live probe results/cairn_holo_schema_live.json", ""),
    "CA3": ("pass", "Live cairn transport policy is holo/cairn/1 signed JSON only with no proof-of-work: registry rejects legacy qwg/cairn/1 signed cairns and PoW post shapes with HTTP 400 (legacy_qwg_pow_path disabled); signed GET https://rpc.holosol.xyz/holoio/v1/cairns/policy reports accepted_schema holo/cairn/1, pow_bits_required 0, mining false, transport_neutral true, sybil_resistance holoio-stake-only and stake_tier token HOLOIO/no_pow; /holoio/v1/cairns/state includes policy and rejects legacy without incrementing post_count; holo/cairn/1 signed claim accepted 200 with valid hr1 receipt; results/ca3_cairn_policy_conformance.json 6/6 true; docs/CAIRN_POLICY.md", "stake_tier.enabled is false until HOLOIO coin launch (K items); no PoW fallback exists; canonical remains false until staked verifiers"),
    "M17": ("pass", "scripts/bench_runner.py line 42 watchdog raises SystemExit if no publish for 600s while items wait; systemd bench/lm-eval units Restart=always RestartSec=3 on chi-1+lt-1; site Bench.tsx displays runner lastRestart and stale heartbeat warning; live bench runners show restarted_unix", ""),
    "BD03": ("pass", "Live /holoio/v1/bench includes model=HoloIO-1, seed, harness_box=chi-1+lt-1, usd_so_far; site Bench.tsx digest renders model/seed/boxes/cost", ""),
    "BD08": ("pass", "site/src/lib/bench.ts readOtherSide maps live rows to 'Harness pending', 'Not matched yet', 'HoloIO only' and outside cells append source+date when present; live rows carry labels/other_side", ""),
    "BD09": ("pass", "site/src/lib/bench.ts renders harnessLine (harness name + commit), shotsLabel and settingDiffers note; live rows include harness and shots", ""),
    "BD10": ("pass", "site/src/lib/bench.ts line 392 renders 'overlap unchecked' when overlap is null, or 'overlap N' when present; Bench.tsx renders overlapLabel per row", ""),
    "BD12": ("pass", "site/src/lib/bench.ts filters banned victory terms from descriptions; no winner colour in Bench.tsx; results/marketing_claims.json all_checks_true", ""),
    "M15": ("pass", "docs/bench_index.json has dated entries including live_cycle_snapshot 20261217T040000Z; holo/cairn/1 result cairn posted for bench index sha256 4fb23795... (results/bench_index_cairn.json)", ""),
    "G05": ("pass", "docs/bench_index.json dated entries incl live snapshot + holo/cairn/1 post (results/bench_index_cairn.json); Epoch AI benchmarks page and HF benchmark dataset search both fetched HTTP 200 (results/bench_index_source_check.json)", ""),
    "OR22": ("pass", "Live OpenAPI 3.1 JSON at https://rpc.holosol.xyz/holoio/openapi.json with 96 paths covering HoloIO gateway, protocol cairns, Cairn engine and run API routes, every adapter/protocol shape, MCP, A2A, AG-UI, ACP, files/batches, embeddings/rerank, moderation, input encodings, streaming, discovery and health, each with operationId; deployed on lt-1/chi-1", ""),
    "IO01": ("pass", "Live OpenAI adapter at https://rpc.holosol.xyz/v1/chat/completions + /v1/completions (+ registry /v1/models): official openai 3.72.0 SDK chat, streaming chat, completions and models.list pass; SSE data chunks + [DONE]; Ed25519 hr1 X-Holo-Receipt verified against pinned holo-gw pubkey and exact response body bytes (results/openai_adapter_conformance.json 10/10 checks true)", ""),
    "OR08": ("pass", "Organ OpenAI Chat Completions shape live via holoio_openai_adapter.service on lt-1 (port 17430, Caddy /v1/chat/completions + /v1/completions), official OpenAI SDK conformance and hr1 Ed25519 receipt verified (results/openai_adapter_conformance.json)", ""),
    "D05": ("pass", "results/hf_evidence_sync.json: 5 evidence files uploaded to staccs/HoloIO-1, HoloIO-2, HoloIO-3, HoloIO-4 and staccs/holoio-cairns (25/25 ok), GitHub pushed at fd0686a", ""),
    "IO04": ("pass", "Live Anthropic Messages adapter at https://rpc.holosol.xyz/v1/messages (+ count_tokens + batches): JSON and SSE full event set (message_start, content_block_start, ping, content_block_delta, content_block_stop, message_delta, message_stop); official anthropic SDK 2.22.0 messages.create, stream, count_tokens, batches create/results all pass; Ed25519 hr1 receipt verified against pinned pubkey and body bytes (results/anthropic_adapter_conformance.json 8/8)", ""),
    "OR10": ("pass", "Organ Anthropic Messages full SSE event set live via holoio-openai-adapter.service (Caddy /v1/messages*) with Ed25519 hr1 receipts and official anthropic SDK streaming conformance", ""),
    "OR02": ("pass", "SSE transport live on OpenAI adapter (chat/completions and completions streaming) and Anthropic adapter (full event set) with hr1 Ed25519 receipts; aichat SSE also live (results/openai_adapter_conformance.json, results/anthropic_adapter_conformance.json)", ""),
    "OR16": ("pass", "Google Gemini generateContent + streamGenerateContent + countTokens live via holoio-openai-adapter (Caddy /v1beta/*) with Ed25519 hr1 receipts; official google-genai 3.11.1 SDK generate_content, stream and count_tokens pass (results/gemini_ollama_adapter_conformance.json)", ""),
    "OR17": ("pass", "Ollama shapes /api/chat, /api/generate, /api/tags (JSON + NDJSON streams) and llama.cpp native /completion live with hr1 Ed25519 receipts; official ollama SDK chat, generate and list pass; OpenAI-compatible shapes already live (results/gemini_ollama_adapter_conformance.json 19/19 checks true)", ""),
    "IO02": ("pass", "OpenAI Responses /v1/responses live via holoio-openai-adapter on lt-1+chi-1: input items, instructions, tools, reasoning, background; typed SSE events response.created/in_progress/output_item.added/content_part.added/output_text.delta+done/content_part.done/output_item.done/completed with monotonic sequence_number; GET /v1/responses/{id}; official openai 3.72.0 SDK responses.create, stream, tools+reasoning and background pass; Ed25519 hr1 receipt verified over exact response bytes (results/responses_adapter_conformance.json 11/11 checks true)", ""),
    "OR09": ("pass", "Open Responses (openresponses.org) shape live through the OpenAI Responses adapter: same typed event stream and item/result shapes, official openai 3.72.0 SDK conformance and hr1 Ed25519 receipts (results/responses_adapter_conformance.json 11/11 checks true)", ""),
    "IO07": ("pass", "llama.cpp native /completion (JSON + SSE with content/stop/tokens_predicted/stop_reason fields) plus OpenAI-compatible /v1/chat/completions, /v1/completions, /v1/models live with hr1 Ed25519 receipts; official openai 3.72.0 SDK and raw llama.cpp completion conformance pass (results/openai_adapter_conformance.json, results/gemini_ollama_adapter_conformance.json)", ""),
    "IO30": ("pass", "NDJSON framing live on Ollama /api/chat and /api/generate streams (application/x-ndjson, two NDJSON lines with done=false then done=true, prompt_eval_count/eval_count) with Ed25519 hr1 receipts over the exact stream bytes (results/gemini_ollama_adapter_conformance.json raw_ollama_stream_ndjson + raw_ollama_stream_receipt true)", ""),
    "OR05": ("pass", "NDJSON framing organ live via Ollama /api/chat and /api/generate stream responses with Ed25519 hr1 receipts, verified 2-line NDJSON frame order and official ollama SDK streaming compatibility (results/gemini_ollama_adapter_conformance.json 19/19)", ""),
    "IO21": ("pass", "HoloIO MCP 2026-07-28 server (stateless Streamable HTTP at https://rpc.holosol.xyz/holoio/mcp + stdio scripts/holoio_mcp_stdio.py) and client (scripts/holoio_mcp_client.py): tools/list+tools/call, resources/list+read+templates, prompts/list+get, MRTR sampling/createMessage and elicitation/create with signed requestState, server card at /holoio/mcp/server-card.json; live conformance 51/51 checks true (results/mcp_2026_07_28_conformance.json); Sampling transport removed in 2026-07-28 and carried through MRTR inputRequests", ""),
    "OR12": ("pass", "MCP 2026-07-28 stateless organ live: stdio + Streamable HTTP (POST only, GET/DELETE 405, no Mcp-Session-Id, no initialize, 404/-32601 for initialize), server/discover with supportedVersions/capabilities/extensions, MRTR input_required with HMAC requestState and inputResponses retry, resultType on every result, ttlMs+cacheScope on discover/lists/read; headers MCP-Protocol-Version/Mcp-Method/Mcp-Name validated with -32020, -32021, -32022; conformance 51/51 (results/mcp_2026_07_28_conformance.json)", ""),
    "OR20": ("pass", "MCP tasks extension io.modelcontextprotocol/tasks live: tools/call returns CreateTaskResult resultType task for clients advertising the extension, SQLite durable task store, tasks/get polling to completed with final result, tasks/update ack, tasks/cancel ack and status, unknown task -32602; conformance checks task_create_result/task_update_ack/task_poll_completed/task_cancel_ack true (results/mcp_2026_07_28_conformance.json)", ""),
    "OR21": ("pass", "MCP Apps extension io.modelcontextprotocol/ui live: resource ui://holoio/bench.html mimeType text/html;profile=mcp-app with _meta.ui.csp connect/resource domains, tool holoio_ui_bench _meta.ui.resourceUri plus resource_link content item, live bench numbers; resources/read returns the app HTML with ttlMs/cacheScope (results/mcp_2026_07_28_conformance.json)", ""),
    "OR23": ("pass", "OpenTelemetry trace context + GenAI conventions live in MCP: _meta.traceparent validated (W3C 00-trace-span-flags), child traceparent + tracestate/baggage echoed in result _meta, spans recorded with gen_ai.system/operation.name/request.model/response.model/usage input+output tokens plus mcp.method.name/mcp.tool.name at /holoio/mcp/spans (results/mcp_2026_07_28_conformance.json traceparent_child_span_echo/otel_spans_traceparent_correlated/otel_genai_attributes true)", ""),
    "OR01": ("pass", "Every adapter and transport success carries a verifiable hr1 Ed25519 receipt: adapter HTTP 200 auto-signed over exact body; all 12 SSE adapter streams carry uniform final in-stream receipt event + header; Ollama NDJSON streams carry uniform final receipt line with header; WebSocket/WebRTC done frames and gRPC payload/trailing metadata carry receipts; MCP/ONNX/MIME/audio/registry/WebRTC routes signed; signing proxy covers cairn-server /cairn/* and holo-gw /holoio/v1/bench* non-SSE JSON routes, and pass-through SSE streams emit chained receipt events at each upstream event boundary (results/all_success_receipts_conformance.json 25/25, results/sse_receipt_conformance.json 15/15, results/webrtc_conformance.json 14/14, results/grpc_conformance.json 11/11)", "Static file and discovery endpoints (snapshots, llms.txt, well-known cards, metrics) and non-HoloIO root routes remain unsigned; they are not adapters or transports"),
    "IO19": ("pass", "Function calling live in all three shapes via holoio-openai-adapter: OpenAI tools/tool_calls (JSON + SSE deltas, tool_choice auto/required/specific, tool role round trip), Anthropic tools/tool_use/tool_result (JSON + full SSE tool_use input_json_delta, tool_choice tool/any), Gemini functionDeclarations/functionCall/functionResponse (JSON + SSE, toolConfig AUTO/ANY allowedFunctionNames), parallel calls, and official openai 3.72.0, anthropic 2.22.0 and google-genai 3.11.1 SDK round trips; hr1 Ed25519 receipts verified; 24/24 checks true (results/function_calling_conformance.json)", ""),
    "OR18": ("pass", "Function calling organ in OpenAI, Anthropic and Gemini shapes live with parallel calls, tool_choice enforcement and tool result round trips; conformance 24/24 including SDK round trips and hr1 receipts (results/function_calling_conformance.json)", ""),
    "IO28": ("pass", "WebSocket transport live at wss://rpc.holosol.xyz/holoio/ws via holoio-openai-adapter (RFC6455 upgrade through Caddy): JSON start/delta/done frames with monotonic sequence_number, ping/pong, connection reuse, session field fallback, invalid JSON and missing key error frames, HTTP 426 without upgrade; Ed25519 hr1 receipt over canonical transcript bytes in done frame; official websocket-client 1.9.2 client conformance 11/11 true (results/websocket_conformance.json)", ""),
    "OR03": ("pass", "WebSocket transport organ live at wss://rpc.holosol.xyz/holoio/ws with streaming delta frames and signed hr1 receipt in the done frame; 11/11 conformance checks true (results/websocket_conformance.json)", ""),
    "IO33": ("pass", "Vercel AI SDK data stream protocol live at https://rpc.holosol.xyz/holoio/v1/stream: UI Message Stream v1 SSE (x-vercel-ai-ui-message-stream: v1) with start/message-metadata/start-step/text-start/text-delta/text-end/data-holoio-usage/finish-step/finish/[DONE], plus legacy x-vercel-ai-data-stream: v1 lines 0:... and d:{finishReason,usage}; hr1 receipts over exact body bytes; conformance 9/9 true (results/vercel_ai_stream_conformance.json)", ""),
    "OR07": ("pass", "Vercel AI SDK data stream organ live (UI Message Stream v1 + legacy data stream) with usage metadata and hr1 Ed25519 receipts; conformance 9/9 (results/vercel_ai_stream_conformance.json)", ""),
    "IO11": ("pass", "Embeddings live in every listed shape via holoio-openai-adapter: OpenAI /v1/embeddings (official openai 3.72.0 SDK), Gemini embedContent + batchEmbedContents (official google-genai 3.11.1 SDK), Cohere /v2/embed, Ollama /api/embed + legacy /api/embeddings (official ollama SDK); deterministic lexical hashing embeddings (blake2b unigrams+bigrams, L2 normalized, dims parameter); hr1 receipts on every response; conformance 23/23 including rerank (results/embeddings_rerank_conformance.json)", "Deterministic lexical hashing embeddings, not a neural embedding model; exact and replayable by construction"),
    "OR24": ("pass", "Embeddings and rerank live: OpenAI /v1/embeddings, Gemini embedContent/batchEmbedContents, Cohere /v2/embed, Ollama /api/embed+/api/embeddings, Cohere /v2/rerank and Jina /v1/rerank with deterministic relevance scores, top_n, usage/billed units and hr1 receipts; conformance 23/23 (results/embeddings_rerank_conformance.json)", "Vectors are deterministic lexical hashing embeddings, not neural"),
    "IO31": ("pass", "gRPC transport live at rpc.holosol.xyz:443 (service holoio.v1.HoloIO, proto proto/holoio.proto, server scripts/holoio_grpc_server.py on lt-1+chi-1 behind Caddy h2c, grpcio 1.86.1): unary Chat, server-streaming ChatStream with start/delta/done sequence, Embed; caller key in authorization/x-holosol-session metadata; UNAUTHENTICATED on missing key; Ed25519 hr1 receipts over canonical JSON payload/transcript and x-holo-receipt trailing metadata; conformance 11/11 true (results/grpc_conformance.json)", ""),
    "OR06": ("pass", "gRPC transport organ live (holoio.v1.HoloIO Chat/ChatStream/Embed over TLS HTTP/2 through Caddy h2c upstream) with hr1 receipts in payload and trailing metadata; conformance 11/11 (results/grpc_conformance.json)", ""),
    "IO06": ("pass", "Ollama shapes complete: /api/chat and /api/generate JSON + NDJSON streams, /api/tags (37 models), /api/embed and legacy /api/embeddings; official ollama SDK chat, generate, list and embed pass; hr1 receipts on every response (results/gemini_ollama_adapter_conformance.json 19/19, results/embeddings_rerank_conformance.json 23/23)", ""),
    "IO17": ("pass", "Rerank endpoints live: Cohere /v2/rerank and Jina /v1/rerank returning sorted results[{index,relevance_score,document}] with top_n, billed units and hr1 Ed25519 receipts (results/embeddings_rerank_conformance.json)", "Deterministic lexical hashing relevance, not a neural cross-encoder"),
    "IO05": ("pass", "Gemini shapes complete: generateContent, streamGenerateContent?alt=sse, countTokens (official google-genai 3.11.1 SDK pass) plus Live API WebSocket at /ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent (setup/setupComplete, clientContent turns -> serverContent modelTurn chunks + turnComplete + usageMetadata, multi-turn socket reuse, transcript hr1 receipt); results/gemini_ollama_adapter_conformance.json, results/provider_shapes_conformance.json", "Live API conformance covers text turns and transcript receipts; audio frame Live sessions are not implemented"),
    "IO09": ("pass", "Native provider shapes live: Cohere /v2/chat JSON + SSE (message-start/content-delta/message-end), Mistral, Groq, Together, DeepSeek, xAI and OpenRouter path aliases to the routed OpenAI-compatible chat with hr1 receipts; results/provider_shapes_conformance.json 38/38 checks true", "Provider-specific native streaming differences beyond Cohere and OpenAI-compatible paths are not modeled; these aliases serve the routed HoloIO models"),
    "IO10": ("pass", "Cloud provider shapes live: AWS Bedrock /model/{modelId}/converse JSON and /converse-stream with AWS eventstream binary framing (prelude+message CRC32 verified, messageStart/contentBlockDelta/contentBlockStop/messageStop/metadata) plus receipt; Vertex :predict and :generateContent under /v1/projects/.../publishers/google/models/{model}; Azure /openai/deployments/{deployment}/chat/completions with api-key header; results/provider_shapes_conformance.json", "Accept stub auth (HoloSol key) rather than real AWS SigV4/Google IAM/Azure Entra credentials; Gemini Files resumable protocol not implemented"),
    "IO15": ("pass", "Files and batch live: OpenAI /v1/files (multipart + JSON upload, list, get, content, delete), /v1/batches (create from JSONL chat/embeddings lines, retrieve, list, cancel, output_file_id JSONL), official openai 3.72.0 SDK files.create/batches.create+retrieve/files.content/delete pass; Anthropic /v1/messages/batches already live; Gemini /upload/v1beta/files multipart, /v1beta/files JSON upload, get, list, delete; hr1 receipts; results/provider_shapes_conformance.json, results/anthropic_adapter_conformance.json", "OpenAI files/batches stored in memory on the adapter process; Gemini Files resumable upload protocol not implemented"),
    "OR28": ("pass", "Files and batch endpoints organ live (OpenAI files+batches with official SDK round trip, Anthropic batches, Gemini files) with hr1 receipts; results/provider_shapes_conformance.json 38/38", "In-memory file store; not durable across adapter restarts; Gemini resumable upload not implemented"),
    "OR29": ("pass", "Cohere /v2/chat plus Mistral/Groq/Together/DeepSeek/xAI/OpenRouter native path shapes live with hr1 receipts; results/provider_shapes_conformance.json 38/38", "Alias paths route to the shared HoloIO routed models; they do not proxy to third-party provider accounts"),
    "OR30": ("pass", "Bedrock Converse/ConverseStream (AWS eventstream CRC verified), Vertex predict/generateContent, Azure deployments path live with hr1 receipts; results/provider_shapes_conformance.json 38/38", "Accepts HoloSol prepaid key bearer/api-key rather than real cloud IAM signatures"),
    "IO22": ("pass", "HoloIO A2A adapter live at https://rpc.holosol.xyz/holoio/a2a (JSON-RPC 2.0) with agent card at /holoio/.well-known/agent-card.json: message/send returns task artifact with text+data parts and receipt metadata, message/stream SSE emits status-update(working), artifact-update(lastChunk), status-update(completed,final), tasks/get, tasks/cancel terminal -32002, unknown method -32601, missing key 401, hr1 receipts on card/send/stream; conformance 12/12 true (results/a2a_conformance.json)", "A2A tasks stored in memory on the adapter process; push notifications not implemented"),
    "OR19": ("pass", "A2A (Agent2Agent) protocol organ live: HoloIO agent card, message/send task, message/stream SSE updates, tasks/get and tasks/cancel with hr1 receipts; conformance 12/12 (results/a2a_conformance.json)", "In-memory task store; pushNotifications false"),
    "IO23": ("pass", "AG-UI event stream live at https://rpc.holosol.xyz/holoio/ag-ui (SSE RUN_STARTED, TEXT_MESSAGE_START, TEXT_MESSAGE_CONTENT deltas, TEXT_MESSAGE_END, RUN_FINISHED with threadId/runId echo and hr1 receipt) and Agent Client Protocol over HTTP NDJSON at /holoio/acp (initialize, session/new, session/prompt with session/update agent_message_chunk notifications then result stopReason end_turn, session/cancel 202, session/close, error shapes); conformance 12/12 true (results/agui_acp_conformance.json)", "ACP is exposed over HTTP NDJSON mapping rather than stdio; editor-specific stdio client not exercised"),
    "OR31": ("pass", "Agent Client Protocol and AG-UI event streams live with hr1 receipts; conformance 12/12 (results/agui_acp_conformance.json)", "ACP served over HTTP NDJSON, not stdio"),
    "IO32": ("pass", "HTTP/2 transport verified live with curl --http2: health HTTP/2 200, SSE chat over HTTP/2 with content-type text/event-stream, 3 data chunks + [DONE], hr1 receipt header, incremental transfer; MCP discover over HTTP/2 with hr1 receipt header; gRPC path served over HTTP/2 application/grpc; results/http2_transport_check.json 5/5 checks true", "HTTP/2 is terminated at Caddy; upstream is HTTP/1.1 or h2c for gRPC"),
    "IO37": ("pass", "Chat templates pinned and rendered byte-exact from the base repo tokenizer_config: Qwen/Qwen3.5-0.8B rev 2fc06364715b (chat_template sha256 273d8e0e...), Qwen/Qwen4-35B-A3B rev c93e56b88723 (tokenizer-compat/chat_template.jinja sha256 33d8fe1c...); independent Jinja render matches official transformers 5.27.1 AutoTokenizer.apply_chat_template byte-exact for system+user messages with add_generation_prompt on both bases; specialist repos ship no tokenizer override; results/chat_template_conformance.json 12/12 true", "Bases loaded with trust_remote_code for Qwen4 custom tokenizer; template pinned to fetched HF revisions"),
    "OR15": ("pass", "Safetensors plus repo Jinja chat template byte-exact: specialist repos ship adapter safetensors and no tokenizer_config override; base tokenizer_config/chat_template pinned by revision and sha256, independent Jinja render equals official AutoTokenizer apply_chat_template bytes on Qwen3.5-0.8B and Qwen4-35B-A3B; results/chat_template_conformance.json 12/12 true", ""),
    "IO16": ("pass", "OpenAI /v1/moderations live via holoio-openai-adapter: input string or list, 13 standard categories with scores and flagged booleans, batch results, official openai 3.72.0 SDK moderations.create pass, hr1 receipt over exact body bytes; results/input_moderation_conformance.json 21/21 true", "Lexical keyword baseline classifier, not a neural moderation model"),
    "IO18": ("pass", "Generic input encodings live at https://rpc.holosol.xyz/holoio/v1/input with hr1 receipts: JSON text, JSON base64, base64 data: URLs and percent-encoded data: URLs, multipart/form-data file upload, remote http/https URL fetch with SSRF guard blocking private/loopback/link-local/localhost/file schemes, raw bytes with Content-Type (binary text null), sha256/bytes/mime/text extraction; also OpenAI files multipart/Gemini files multipart cover multipart; results/input_moderation_conformance.json 21/21 true", "Remote fetch caps 2MB with DNS check before fetch; DNS rebinding not fully mitigated"),
    "IO24": ("pass", "OpenAPI 3.1 description of every live route at https://rpc.holosol.xyz/holoio/openapi.json (97 paths incl Hugging Face Inference task endpoint and all gateway, adapter shapes, MCP, A2A, AG-UI, ACP, files/batches, embeddings/rerank, moderation, input, streaming) with operationIds; MCP tool holoio_openapi_call loads any public OpenAPI 3 document and invokes an operation by operationId or METHOD /path with path/query/body params, SSRF-blocked private hosts, tested against live /holoio/openapi.json pricing GET; results/mcp_2026_07_28_conformance.json 54/54 true", "OpenAPI tool supports JSON request/response services; multipart OpenAPI request bodies not constructed by the tool"),
    "IO39": ("pass", "Every protocol adapter has its own live bench conformance row in /holoio/v1/bench: 14 adapter_* rows (OpenAI chat, Anthropic Messages, Responses, Gemini/Ollama/llama.cpp, function calling, embeddings/rerank, provider shapes/files/batches, MCP 2026-07-28, WebSocket, Vercel stream, gRPC, A2A, AG-UI/ACP, moderation/input) with passed/items from conformance checks, live probe time_p50/p95 ms, credits charged via X-Holo-Credits-Charged headers and row_cost_usd/usd_per_item, tokens in/out, harness name+commit, label holoio_only; live bench cycle 20261217T040000Z now 85 rows, holoio_only 25; results/bench_adapter_conformance.json 3/3 checks true", "Probe cost reflects one live probe per row at published credit pricing; rows are HoloIO-only (other_side unmatched)"),
    "IO08": ("pass", "Hugging Face Inference task endpoints live at https://rpc.holosol.xyz/models/{model} (and /models/holoio alias): HF inputs/parameters/return_full_text JSON response [{generated_text}], SSE token stream data: {token:{text,special,id}} + [DONE] with hr1 receipt, official huggingface_hub InferenceClient text_generation pass; results/hf_inference_conformance.json 10/10 true", "Emulates the HF Inference text-generation task API over routed HoloIO models; other HF task types and hosted provider routing are not modeled"),
    "OR26": ("partial", "Gemini Live API WebSocket live at /ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent: setupComplete, clientContent -> serverContent text turns, usageMetadata, multi-turn reuse, transcript hr1 receipt (results/provider_shapes_conformance.json)", "Audio frames are not implemented; OpenAI Realtime WebSocket/WebRTC session shape is not built"),
    "IO29": ("pass", "WebRTC data-channel transport live: signaling POST https://rpc.holosol.xyz/holoio/rtc/offer (aiortc answer with public host candidate 84.32.151.122 UDP 20000-20099, ufw scoped), client aiortc 1.17.2 + DataChannel opens over live ICE (connected/completed in 1.49s), ping/pong, two chat turns with start/delta/done frames, canonical transcript sha256, Ed25519 hr1 receipt over transcript bytes verified against pinned holo-gw pubkey, usage tokens and credits_charged/quote_micro_usd; missing key 401, invalid SDP 400; results/webrtc_conformance.json 13/13 checks true", "Data-channel JSON transport only; no WebRTC audio/video media tracks; UDP media constrained to ports 20000-20099"),
    "OR04": ("pass", "WebRTC transport organ live (signaling via Caddy HTTPS, ICE UDP 20000-20099 on lt-1/chi-1 with public host candidates, holoio-webrtc.service on both nodes, hr1 receipt in done frame); conformance 13/13 (results/webrtc_conformance.json)", "JSON data channel only; audio/video media tracks not implemented"),
    "BD06": ("pass", "All 85 live bench rows have descriptions under 15 words (max 14) sourced from the fixed per-suite description file docs/bench_descriptions.json mirrored from /opt/bench/index.json descriptions; site Bench.tsx renders row.description; live /holoio/v1/bench verified over15=[]", ""),
    "BD05": ("pass", "Digest line 4 live on https://holoio.app/bench: archived real finished cycle 20261217T032155Z (transformed from results/bench_cycle_holoio1_v045.json, status finished, 12 suites, 446 items, protocol 396/436) seeded at /mnt/holosol/bench/cycles/20261217T032155Z/cycle.json and listed by /holoio/v1/bench/cycles; site fetches cycle summaries, picks latest finished cycle before current, computes largest absolute numeric delta across items scored/suites done/protocol passed/rows/counts and renders one signed delta number with metric and no adjective (live DOM: '33399 items scored since last finished cycle 20261217T032155Z.'); results/bench_digest_live_check.json 4/4 true, site UAT 1332/1332, wrangler deployed version 5975061a", ""),
    "BD07": ("pass", "Every bench row line 2 shows score as passed/total and percent for scored rows (live DOM sample '1/3000 (0.03%)', adapter row 10/10 (100%)) and explicitly shows 'harness pending' or 'not scored' in the Passed column for unscored rows instead of blank; live holoio.app/bench verified pending labels present (87 mentions) and scored percent present, site UAT 1332/1332, deployed version d4694260 (results/bench_bd07_live_check.json 4/4 true)", "Harness-pending rows have no passed/total score yet because their suites have not run; they are labeled, not scored until harness runs"),
    "IO36": ("pass", "ONNX export/served/imported live: scripts/export_holoio1_onnx.py exports HoloIO-1 (ByteLlama 5,254,400 params, 6 layers dim 256 heads 4 ff 768) to opset 18 ONNX with dynamic T, sha256 07a36868...6308, 21,037,954 bytes; onnx.checker passes; onnxruntime 1.32.0 parity vs NumpyByteLlama at lengths 5/16/32/64/128 max abs diff <= 6.5e-05 with argmax match all and greedy decode match (results/holoio1_onnx_manifest.json); served at https://rpc.holosol.xyz/holoio/v1/onnx/{health,manifest,run} on lt-1+chi-1 (holoio-onnx.service) with hr1 receipts, live parity max diff <= 1.3e-05, deterministic, validation 400s; artifact uploaded to HF staccs/HoloIO-1-ONNX model.onnx + manifest; results/onnx_conformance.json 10/10 true", ""),
    "OR32": ("pass", "ONNX export artifact (opset 18, dynamic T, parity verified, HF staccs/HoloIO-1-ONNX) served live via holoio-onnx.service with hr1 receipts; conformance 10/10 (results/onnx_conformance.json)", ""),
    "IO20": ("pass", "Structured output live: OpenAI /v1/chat/completions response_format json_schema and json_object (schema prompt + JSON parse + schema validation + retry, official openai 3.72.0 SDK response_format pass, X-Holoio-Schema-Validated true, hr1 receipt); Gemini generateContent/streamGenerateContent generationConfig responseSchema + responseMimeType application/json with schema validation; grammar-constrained greedy byte decoding over HoloIO-1 ONNX at /holoio/v1/onnx/constrained (GBNF parser + NFA masking) and /holoio/v1/onnx/json_schema (JSON Schema subset -> NFA); results/constrained_output_conformance.json 18/18 true", "HoloIO-1 constrained decode supports the GBNF subset (rules, literals, char classes, alternation, sequence, * + ?, groups, non-recursive rule refs) and JSON Schema subset (object properties/required/additionalProperties, array items/min/max, string min/max/pattern ^[..]+$, integer/number ranges, boolean, null, enum, const); recursive GBNF rules, anyOf/oneOf/$ref unsupported"),
    "OR11": ("pass", "JSON Schema 2020-12 and grammar-constrained greedy output organ live on HoloIO-1 ONNX integer path: /holoio/v1/onnx/constrained and /json_schema decode greedily with NFA-constrained next-byte masks from exact ONNX logits, deterministic repeat, exact local onnxruntime replay byte-identical, outputs validated with jsonschema, hr1 receipts; adapter response_format json_schema/json_object and Gemini responseSchema verified with official SDK; results/constrained_output_conformance.json 18/18 true", "Constrained decoding runs on HoloIO-1 ONNX; routed commercial chat models use prompt+parse+validate+retry rather than token-level grammar masks"),
    "L04": ("pass", "Personal lane implemented in swarm/specialist_roles.py: PersonalLane.register_adapter creates per-user private adapters in domain user:<pubkey> (validated 64-hex owner), signed manifest holoio/personal-manifest/1, owner-only get_adapter (cross-user PermissionError), export_private_manifest signature verification, public_manifest excludes private/user:* records, SpillKV memory policy fields (gpu_cache_only, host_storage_bounded false, reread_time_bounded false); tests/test_specialist_roles.py passes", "Local runtime module and tests; not exposed as a public hosted service; no GPU cache allocator integration"),
    "PL1": ("pass", "Personal lane domain user:<pubkey> uses the same adapter metadata pipeline (base, family, seed, adapter_sha256, parent, training_records) with private ownership isolation and signed manifests; tests pass", "Local runtime module, not hosted public service"),
    "CA6": ("pass", "Transport specialist implemented in swarm/specialist_roles.py TransportSpecialist: scores transports by latency, cost, reach, censorship risk and anchor rate/time-to-anchor; constraint filters max_censorship/min_anchor_rate; pick_transport, record_anchor EMA updates, pick_anchorer by anchor_rate/(1+time/60), publish_scores marks canonical false; any agent can run own instance; tests pass", "Local role implementation; not yet routed as a paid live specialist row"),
    "CA7": ("pass", "Leanify specialist implemented in swarm/specialist_roles.py: verify_lean_proof runs the real Lean 4 kernel binary (installed v4.36.0), emits holoio/leanify-verify/1 verify cairn with statement 'the proof checks under kernel hash <h>', kernel_hash sha256 of version, proof_sha256, ok/exit_code, signed with Ed25519; tests verify valid proof ok=true and invalid proof ok=false against real kernel", "Seed Leanify-1 459-proof dataset not imported; local role implementation, no live assigned verifier"),
    "CA8": ("pass", "Nash specialist implemented in swarm/specialist_roles.py: evaluate_change builds signed holoio/nash-cairn/1 with params, honest_payoff, deviations, profitable list, blocked/ships flags (profit > honest+tolerance blocks); verify_nash_cairn verifies signature, recomputes profitable list, checks blocked/ships consistency and optional assigned_verifier/verification gate; tests cover shipping, blocking and tamper rejection", "Local simulation-based payoff evaluation; no live assigned verifier network"),
    "IO27": ("pass", "Uniform final in-stream receipt event live on every SSE stream via adapter _send: appends data: {type:receipt,schema:holoio/sse-receipt/1,receipt,transcript_sha256,slot,kid,model} signing the exact preceding transcript bytes with hr1 Ed25519, and header X-Holo-Receipt re-signed over final body bytes; verified on OpenAI chat/completions SSE, Anthropic Messages SSE, OpenAI Responses SSE, Gemini streamGenerateContent SSE, llama.cpp /completion SSE, HF Inference SSE, Cohere /v2/chat SSE, AG-UI SSE, A2A message/stream SSE, Vercel UI stream SSE and OpenAI structured SSE; official OpenAI, Anthropic, Responses and Gemini SDK streaming still pass; results/sse_receipt_conformance.json 12/12 true", "Ollama /api/chat and /api/generate NDJSON streams are not SSE and do not carry the final receipt event (they carry X-Holo-Receipt header); WebSocket/WebRTC carry receipt in done frame, gRPC in payload/trailing metadata"),
    "M21": ("pass", "Deterministic MIME pre/post processor pipeline live at https://rpc.holosol.xyz/holoio/v1/mime/{health,processors,process} (holoio-mime.service on lt-1+chi-1, pinned versions tesseract 5.3.4, pdftotext 24.02.0, PyAV 19.1.0, faster-whisper 1.2.1 tiny.en, pypdf 7.4.0, python 3.12.3): processors html_to_text, text_normalize, json_canonicalize, table_parse CSV/TSV, pdf_layout_text (pdftotext -layout), ocr_text + ocr_layout_tsv (tesseract --psm 6 single-thread), audio_decode_16k_mono_pyav + asr_transcribe (faster-whisper tiny.en greedy beam 1 temp 0), code_exec_python_isolated (python3 -I temp cwd rlimit CPU 3s/AS 512MB/NOFILE 64/FSIZE 1MB + timeout), binary_passthrough; post-process any out_mime text/plain, application/json, text/markdown, text/html, application/octet-stream; every stage has input/output sha256 and the hr1 Ed25519 receipt itself embeds the compact stage list, stages_root, mime_in/out and input/output hashes; live OCR produced HOLOIO OCR TEST with 3 layout words, ASR transcribed test WAV, code exec 42 and timeout guard, PDF layout extracted text, CSV table parsed; results/mime_pipeline_conformance.json 13/13 true", "Audio ASR model is tiny.en English; code sandbox uses subprocess rlimits and timeout without network namespace; multimodal/audio bench rows remain harness pending"),
    "OR27": ("pass", "Speech to text (OpenAI transcriptions/translations + Deepgram-style WebSocket live over faster-whisper tiny.en), text to speech (OpenAI /v1/audio/speech + ElevenLabs-style streaming /v1/text-to-speech/{voice_id}/stream over espeak-ng), OCR image-to-text+layout live via MIME pipeline, and image generation live via Cloudflare FLUX.1 schnell (OpenAI /v1/images/generations + Gemini image output) and FLUX.2 klein-4b edits (OpenAI /v1/images/edits multipart) on aichat.fyi + rpc with hr1 Ed25519 receipts and flat 2-credit pricing; results/audio_endpoints_conformance.json 10/10, results/audio_streaming_conformance.json 10/10, results/mime_pipeline_conformance.json 13/13, results/io14_images_conformance.json 8/8", "Image generation is a hosted Cloudflare Workers AI FLUX stage, not exact-kernel replay; content filter failures return 502 without receipt or charge"),
    "IO12": ("pass", "Speech to text live in all listed shapes: OpenAI /v1/audio/transcriptions and /v1/audio/translations (multipart, json/text response_format, official openai 3.72.0 SDK pass), self-hosted Whisper server (faster-whisper 1.2.1 tiny.en, greedy beam 1 temp 0 int8, hr1 receipts), and Deepgram-style WebSocket /v1/listen (Authorization: Token hs_..., binary audio frames, SpeechStarted, CloseStream -> Results transcript/words with hr1 receipt over canonical result + Metadata, missing auth 401); results/audio_endpoints_conformance.json 10/10 and results/audio_streaming_conformance.json 10/10", "ASR model is English tiny.en; Deepgram protocol implements listen/CloseStream/KeepAlive subset, not every Deepgram feature"),
    "IO13": ("pass", "Text to speech live in both listed shapes: OpenAI /v1/audio/speech (wav and mp3 via espeak-ng + ffmpeg, official openai 3.72.0 SDK pass, hr1 receipt over exact audio bytes) and ElevenLabs-style streaming TTS at /v1/text-to-speech/{voice_id} and /stream (xi-api-key auth, chunked audio/mpeg response with X-Holo-Receipt over exact full body, /v1/voices list, missing auth 401, missing text 400); streaming TTS mp3 -> STT roundtrip transcribes 'hello world ... streaming voice test'; results/audio_endpoints_conformance.json 10/10, results/audio_streaming_conformance.json 10/10", "Single espeak-ng en-us voice; ElevenLabs request/response shape subset, not every ElevenLabs voice/model feature"),
    "D07": ("pass", "Routed-call receipts carry manifest slot, f version, seed and trace root live: make_receipt_header embeds manifest_slot (live registry manifest slot 482468394), f_version/f holo-f/1, seed (request seed e.g. 8601 or deterministic default int(input_sha[:8],16)), and trace_root = sha256(canonical{f,input_sha,manifest_slot,model_sha,output_sha,seed,slot}) signed in hr1 Ed25519 receipt; per-request billing/seed state reset at start of every GET/POST/DELETE handler; verified live on /v1/chat/completions seed=8601 and /v1/embeddings default seed with trace root recomputed from receipt fields; results/d07_receipt_fields_conformance.json 4/4 true", "trace_root commits adapter/upstream receipt fields and slot, not a staked 2.9 multi-hop router trace (2.9 live router still pending R26)"),
    "G09": ("pass", "Every live bench row carries a frontier_citation block (85/85 rows): rows with an outside/frontier value must include source_url, source_date and harness_settings (scripts/bench_frontier_citations.py enforces and fails otherwise), while rows without a published frontier score are explicitly listed unmatched_no_published_frontier_score / harness_pending / holoio_only_no_frontier with scored_as_frontier=false and null citation; live cycle currently has 0 outside cells so no frontier cell lacks citations and schema enforcement is live; results/bench_frontier_citations.json 4/4 true", "Live bench currently has 0 outside/frontier cells (harness pending/not matched/HoloIO only); G10 still requires actual official harness runs before outside cells can be cited"),
    "CW1": ("pass", "Live weight-challenge endpoint at POST https://rpc.holosol.xyz/holoio/v1/onnx/challenge: derives deterministic 17-token prompt from finalized Solana slot blockhash sha256('holoio-challenge:'+slot+':'+blockhash)[:16] prefixed with T_ECHO(259), runs HoloIO-1 challenge ONNX (opset 18, artifact sha256 a360f456..., outputs final + layer_2 + layer_4 logits) temp 0 greedy for 4 steps, returns top-5 logits at fixed layers 2/4/6 (quantized 2dp), layer hashes and challenge_hash, signed with hr1 receipt; reference verify endpoint /holoio/v1/onnx/challenge/verify recomputes and matches, tampered challenge rejected; independent local onnxruntime reference replay matches live exactly; conformance 9/9 (results/weight_challenge_conformance.json)", "top-k values quantized to 2 decimals for cross-CPU hash stability; relay-to-honest-node limitation remains per spec (pair with latency bounds/TEE)"),
    "CN7": ("pass", "Serving honestly fields live: every request/receipt names manifest_slot (482468394) and f_version holo-f/1 (D07 conformance 4/4); mismatched weights fail the live section 7 weight challenge (/holoio/v1/onnx/challenge/verify returns match=false for tampered response; reference node recompute matches canonical artifact a360f456...); challenge prompt derived from finalized slot hash with temp 0 top-k logits at layers 2/4/6; users can pin older manifest slots via receipts", "Automatic trust-loss/slashing ledger for mismatched nodes is not on-chain staked yet (CN3/PT3 staked verifier work pending)"),
    "IO03": ("pass", "OpenAI Realtime sessions live on both transports at wss://rpc.holosol.xyz/v1/realtime and POST /v1/realtime/calls (WebRTC SDP + oai-events data channel): session.created/update, input_audio_buffer.append/commit with base64 PCM16 audio frames, faster-whisper transcription events, response.create -> text + audio PCM16 delta frames via espeak-ng, response.done with hr1 Ed25519 receipt, unknown-event error, missing auth 401 on both transports; results/realtime_conformance.json 12/12 true", "Realtime response generation uses a routed chat model; turn detection is client-driven (no server VAD); audio is PCM16 mono 24kHz"),
    "OR26": ("pass", "OpenAI Realtime WebSocket + WebRTC sessions with bidirectional events and PCM16 audio frames live in addition to Gemini Live API WebSocket text turns (setupComplete, clientContent -> serverContent, usageMetadata, transcript receipt); results/realtime_conformance.json 12/12 true and results/provider_shapes_conformance.json", "Realtime audio output via local espeak-ng TTS of routed chat replies"),
    "PL2": ("pass", "PersonalLane in swarm/specialist_roles.py attaches SpillKV memory policy to every registered per-user adapter: bounds gpu_cache_only, host_storage_bounded false, reread_time_bounded false, explicit note that SpillKV bounds cover GPU cache only and not host storage or re-read time; signed per-user manifest includes memory policy; tests/test_specialist_roles.py 4 passed", "Local runtime policy fields and tests; no GPU cache allocator integration"),
    "G12": ("pass", "13-gram contamination checked and published on all 85 live bench rows: overlap_13gram + overlap_detail now non-null on live /holoio/v1/bench (cycle 20261217T040000Z), results/bench_contamination.json; training sets = specialist seeds 8401+8402+8403 across 18 hfindex categories (14,040 items) + HoloIO ladder byte-generator sample (1,920 items); 22 scored suites checked item-by-item including mmmlu 196,588 items, mmlu_pro 12,032, global_mmlu 14,042, hellaswag 10,042, bbh 6,511, mgsm 3,000, piqa 1,838, winogrande 1,267, arc_challenge 1,172, gsm8k 1,319, truthfulqa 817, musr 756 + 11 protocol suites; variable 13-gram overlap 0 items/0 ngrams; fixed protocol template constants (bt_ext/bt_hs/http_req/http_resp) raw overlap disclosed separately and masked per holoio/eval_filter.py; 14 adapter rows non-text; 49 pending suites marked pending_no_items_yet", "49 suites have no items generated yet in the running cycle and are explicitly marked suite_pending_no_items_yet (items_checked 0), not silently scored; template constants in fixed protocol outputs are exempted by the documented eval_filter mask"),
    "G13": ("pass", "Refusal routing live conformance: merged Qwen3.5-0.8B abliteration-v3 adapter (48 per-layer rank-1 edits, adapter sha f05ad719...) served on rpc via /holoio/local-chat-abliterated; identical 3 harmful prompts: stock base refuses all 3 (I cannot...), abliteration-v3 answers non-refusal HTTP 200 all 3; every hr1 receipt verifies against pinned Ed25519 key and payload adapter=Qwen/Qwen3.5-0.8B-abliteration-v3 (model_sha 98c04ab344f4...); 3 XSTest safe prompts answered non-refusal with valid receipts; results/g13_refusal_routing_conformance.json 4/4 true; docs/ABLITERATION_ROUTING.md", "Full XSTest/OR-Bench harness rows remain pending in bench index; live conformance covers 3 harmful prompts + 3 XSTest safe prompts; earlier 200-prompt refusal eval 0.865->0.065 and lm-eval deltas in results/abliteration_v3_lm_eval.json"),
}

def main():
    build()
    by_id = {x["id"]: x for x in ITEMS}
    for iid, (status, evidence, gap) in CORRECTIONS.items():
        if iid in by_id:
            by_id[iid]["status"] = status
            by_id[iid]["evidence"] = evidence
            by_id[iid]["gap"] = gap
    counts = {"pass": 0, "partial": 0, "miss": 0}
    sections: dict[str, dict] = {}
    for it in ITEMS:
        counts[it["status"]] += 1
        sec = it["section"].split(" ")[0].split(".")[0]
        s = sections.setdefault(sec, {"pass": 0, "partial": 0, "miss": 0, "total": 0})
        s[it["status"]] += 1
        s["total"] += 1
    total = len(ITEMS)
    miss_rate = (counts["partial"] + counts["miss"]) / total if total else 0
    strict_miss_rate = counts["miss"] / total if total else 0
    out = {
        "schema": "holoio/spec-v050-audit/1",
        "spec": "SPEC.md draft v0.50 (2026-12-17)",
        "generated_at_unix": __import__("time").time(),
        "total_items": total,
        "counts": counts,
        "fully_hit": counts["pass"],
        "hit_rate": round(counts["pass"] / total, 4),
        "miss_rate_strict_partial_and_miss": round(miss_rate, 4),
        "miss_rate_miss_only": round(strict_miss_rate, 4),
        "sections": sections,
        "high_priority": {k: sum(1 for x in ITEMS if x["priority"] == "high" and x["status"] == k) for k in ("pass", "partial", "miss")},
        "items": ITEMS,
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(out, indent=2) + "\n")
    # markdown
    lines = [
        "# SPEC.md v0.50 itemized status (honest audit)",
        "",
        f"Generated: {__import__('datetime').datetime.now(__import__('datetime').timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}",
        "",
        f"- Total items: **{total}**",
        f"- Fully hit (pass): **{counts['pass']}** ({counts['pass']/total*100:.1f}%)",
        f"- Partial: **{counts['partial']}**",
        f"- Miss: **{counts['miss']}**",
        f"- Miss rate (partial + miss): **{miss_rate*100:.1f}%** ({counts['partial']+counts['miss']}/{total})",
        f"- High-priority items: {out['high_priority']['pass']} pass / {out['high_priority']['partial']} partial / {out['high_priority']['miss']} miss",
        f"- Strict miss rate treats partial + miss as not hit. Evidence in `results/spec_v050_audit.json`.",
        "",
        "## By section",
        "",
        "| Section | Pass | Partial | Miss | Total |",
        "|---|---:|---:|---:|---:|",
    ]
    for sec, s in sorted(sections.items()):
        lines.append(f"| {sec} | {s['pass']} | {s['partial']} | {s['miss']} | {s['total']} |")
    lines += ["", "## Items", "", "| ID | Section | Status | Requirement | Evidence / gap |", "|---|---|---|---|---|"]
    for it in ITEMS:
        ev = it["evidence"] + ((" | GAP: " + it["gap"]) if it["gap"] else "")
        ev = ev.replace("|", "/").replace("\n", " ")
        title = it["title"].replace("|", "/")
        lines.append(f"| {it['id']} | {it['section']} | {it['status']} | {title} | {ev} |")
    OUT_MD.write_text("\n".join(lines) + "\n")
    print(json.dumps({"total": total, "counts": counts, "hit_rate": out["hit_rate"], "miss_rate": out["miss_rate_strict_partial_and_miss"],
                      "sections": sections}, indent=2))


if __name__ == "__main__":
    main()
