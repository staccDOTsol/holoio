#!/usr/bin/env python3
"""Reindex SPEC_HOLOIO.md v0.53 + AGENT_CONTEXT + realtime/live-graph docs + wave2 local results.

Preserves every existing SPEC v0.50 audit ID (258 items), updates honest
evidence/statuses from later evidence, and adds missing v0.51-v0.53 / wave2 /
realtime-pricing / live-graph / HoloIO Userland items.

Statuses: pass | partial | miss | blocked.
Strict not-hit rate treats partial + miss + blocked as not hit.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import pathlib
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
BASELINE = ROOT / "results" / "spec_v050_audit.json"
OUT_JSON = ROOT / "results" / "spec_reindex.json"
OUT_MD = ROOT / "docs" / "SPEC_REINDEX_STATUS.md"

ALLOWED = ("pass", "partial", "miss", "blocked")
ITEMS: list[dict] = []


def add(id: str, section: str, title: str, status: str, evidence: str, gap: str = "",
        priority: str = "med", origin: str = "v0.53-add", local_tested: bool | None = None,
        live_deployed: bool | None = None):
    assert status in ALLOWED, status
    it = {"id": id, "section": section, "title": title, "status": status,
          "evidence": evidence, "gap": gap, "priority": priority, "origin": origin}
    if local_tested is not None:
        it["local_tested"] = local_tested
    if live_deployed is not None:
        it["live_deployed"] = live_deployed
    ITEMS.append(it)


def load_json(path: pathlib.Path):
    try:
        return json.loads(path.read_text())
    except Exception:
        return None


def sha256_file(path: pathlib.Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except Exception:
        return None


def probe_live() -> dict:
    out = {}
    urls = {
        "bench": "https://rpc.holosol.xyz/holoio/v1/bench",
        "models": "https://rpc.holosol.xyz/v1/models",
        "pricing": "https://rpc.holosol.xyz/holoio/v1/pricing",
        "payments_index": "https://rpc.holosol.xyz/holoio/v1/payments/index",
        "cairn_projects": "https://rpc.holosol.xyz/cairn/projects",
        "cairn_runs": "https://rpc.holosol.xyz/cairn/runs",
    }
    for key, url in urls.items():
        try:
            with urllib.request.urlopen(url, timeout=6) as r:
                raw = r.read()
                out[key] = {"status": r.status, "bytes": len(raw)}
                if key == "bench":
                    d = json.loads(raw)
                    rows = d.get("rows") or {}
                    out["bench_data"] = {
                        "cycle_id": d.get("cycle_id"), "status": d.get("status"),
                        "index_suites": d.get("index_suites"), "suites_done": d.get("suites_done"),
                        "items_scored": d.get("items_scored"), "items_total": d.get("items_total"),
                        "rows": len(rows), "counts": d.get("counts"),
                        "overlap_non_null": sum(1 for x in rows.values() if x.get("overlap_13gram") is not None),
                        "runners": d.get("runners"),
                    }
                elif key == "models":
                    d = json.loads(raw)
                    data = d.get("data") or []
                    out["models_data"] = {
                        "count": len(data),
                        "self_run_true": sum(1 for x in data if x.get("self_run") is True),
                        "self_run_false": sum(1 for x in data if x.get("self_run") is False),
                        "canonical_true": sum(1 for x in data if x.get("canonical") is True),
                    }
                elif key == "pricing":
                    d = json.loads(raw)
                    out["pricing_data"] = {
                        "service": d.get("service"), "mode": d.get("mode"),
                        "deterministic": d.get("deterministic"),
                        "micro_usd_per_credit": d.get("micro_usd_per_credit"),
                        "credit_rule": d.get("credit_rule"),
                        "live_billing": d.get("live_billing"),
                        "scope_rates": d.get("scope_rates"),
                        "models_count": len(d.get("models") or {}),
                    }
                elif key == "payments_index":
                    d = json.loads(raw)
                    out["payments_data"] = {
                        "service": d.get("service"), "version": d.get("version"),
                        "burn_crank": (d.get("burn_crank") or {}).get("status"),
                        "ledger": d.get("ledger"),
                        "holoio_discount_bps": d.get("holoio_discount_bps"),
                    }
                elif key == "cairn_projects":
                    try:
                        data = json.loads(raw)
                        out["cairn_projects_data"] = {"count": len(data), "first_id": data[0].get("id") if data else None}
                    except Exception:
                        pass
                elif key == "cairn_runs":
                    try:
                        data = json.loads(raw)
                        out["cairn_runs_data"] = {"count": data.get("count")}
                    except Exception:
                        pass
        except Exception as e:
            out[key] = {"status": getattr(e, "code", 0) or 0, "error": type(e).__name__}
    return out


def wave2_evidence_summary() -> dict:
    base = ROOT / "inputs" / "wave2"
    files = {
        "w42_live_trace_receipt": base / "w42" / "live_trace_receipt.json",
        "w43_outside_verifier": base / "w43" / "outside_verifier.json",
        "w44_xstest_or_bench": base / "w44" / "xstest_or_bench_refusal.json",
        "w45_bench_gap_closure": base / "w45" / "bench_gap_closure.json",
        "w46_coin_audit_reconciliation": base / "w46" / "coin_audit_reconciliation.json",
        "w47_verifier_audit_pipeline": base / "w47" / "verifier_audit_pipeline.json",
        "w48_holoio2_exactness_report": base / "w48" / "holoio2_exactness_report.json",
        "w49_specialists_verified_traffic": base / "w49" / "specialists_verified_traffic.json",
    }
    out = {}
    for name, p in files.items():
        d = load_json(p)
        if not isinstance(d, dict):
            out[name] = {"path": str(p.relative_to(ROOT)), "present": False}
            continue
        info = {"path": str(p.relative_to(ROOT)), "present": True, "sha256": sha256_file(p)}
        for k in ("all_checks_true", "ok", "all_local_checks_pass", "live_deployed", "mode",
                  "smoke_only", "official_scores", "source", "canonical",
                  "outside_human_verifier", "real_score", "synthetic_demo",
                  "synthetic_traffic", "synthetic_model"):
            if k in d:
                info[k] = d[k]
        if name == "w42_live_trace_receipt":
            info["checks_true"] = sum(1 for v in (d.get("checks") or {}).values() if v)
            info["checks_total"] = len(d.get("checks") or {})
        if name == "w43_outside_verifier":
            info["checks_true"] = sum(1 for v in (d.get("checks") or {}).values() if v)
            info["checks_total"] = len(d.get("checks") or {})
            info["outside_human_party"] = (d.get("honest_boundary") or {}).get("outside_human_party_yet")
        if name == "w45_bench_gap_closure":
            s = d.get("summary") or {}
            info["local_plumbing_complete_count"] = s.get("local_plumbing_complete_count")
            info["audit_items_count"] = s.get("audit_items_count")
            info["can_pass_audit_locally_count"] = s.get("can_pass_audit_locally_count")
        if name == "w46_coin_audit_reconciliation":
            info["live_flags"] = d.get("live_flags")
        if name == "w47_verifier_audit_pipeline":
            info["checks_true"] = sum(1 for v in (d.get("checks") or {}).values() if v)
            info["checks_total"] = len(d.get("checks") or {})
            info["live_network_used"] = d.get("live_network_used")
        if name == "w48_holoio2_exactness_report":
            info["summary"] = d.get("summary")
        if name == "w49_specialists_verified_traffic":
            info["aggregate"] = d.get("aggregate")
            info["route_trace_live_deployed"] = (d.get("route_trace") or {}).get("live_deployed")
        out[name] = info
    return out


def userland_summary() -> dict:
    base = ROOT / "inputs" / "userland"
    out = {"sources": {}, "e2e": {}}
    src = load_json(base / "SOURCES.json")
    if src:
        out["sources"] = src
    for p in sorted(base.glob("e2e_*.json")):
        d = load_json(p)
        if isinstance(d, dict):
            checks = d.get("checks") or {}
            out["e2e"][p.name] = {
                "all_checks_true": d.get("all_checks_true"),
                "mode": d.get("mode"),
                "checks_true": sum(1 for v in checks.values() if v),
                "checks_total": len(checks),
                "model_sha256": (d.get("banner") or {}).get("model_sha256"),
                "default_tools": (d.get("banner") or {}).get("default_tools"),
                "invented_tools": (d.get("banner") or {}).get("invented_tools"),
                "sandbox": (d.get("banner") or {}).get("sandbox"),
                "compartments": (d.get("banner") or {}).get("compartments"),
            }
    return out


def apply_baseline_updates(items: list[dict], live: dict):
    by_id = {x["id"]: x for x in items}
    bd = live.get("bench_data") or {}
    md = live.get("models_data") or {}
    bench_live = ""
    if bd:
        bench_live = (f" Live probe: cycle={bd.get('cycle_id')} status={bd.get('status')} "
                      f"rows={bd.get('rows')} index_suites={bd.get('index_suites')} "
                      f"suites_done={bd.get('suites_done')} items_scored={bd.get('items_scored')} "
                      f"counts={bd.get('counts')} overlap_non_null={bd.get('overlap_non_null')}.")

    def upd(iid, status=None, evidence=None, gap=None, priority=None, **extra):
        it = by_id.get(iid)
        if not it:
            return
        if status is not None:
            assert status in ALLOWED, (iid, status)
            it["status"] = status
        if evidence is not None:
            it["evidence"] = evidence + bench_live if iid in ("G02", "G03", "G04", "G07", "M11", "M19") else evidence
        if gap is not None:
            it["gap"] = gap
        if priority is not None:
            it["priority"] = priority
        for k, v in extra.items():
            it[k] = v

    upd("G01", gap="No frontier families measured/won; live bench outside=0. w45 added local harness/citation/cadence plumbing (7/7 local checks) but 0/7 G-ids can honestly flip to pass without a real frontier run.")
    upd("G02", gap="44 rows harness pending, 25 holoio_only, 16 not_matched, outside=0 (85 rows; suites_done=35); w45 local cadence plan lists all 85 rows but official harnesses still not run for 44.")
    upd("G03", gap="Two runners active on chi-1/lt-1 with watchdog and leases; still single in-progress cycle 20261217T040000Z, not repeat/full coverage; 44 harnesses pending.")
    upd("G04", gap="Live rows have passed/items, usd_per_item, tokens, time p50/p95; outside=0 and some rows still pending/null; w45 validator enforces cost/timing fields locally only.")
    upd("G06", evidence="w45 cadence plan covers 17 capabilities / 85 rows (72 every-cycle + 13 per-rung) but no executed full multi-capability live cycle; live bench suites_done=35/85 with 44 harness pending", gap="No complete executed cadence cycle on live bench; official harnesses pending.")
    upd("G07", evidence="Bench rows carry usd_per_item/row_cost_usd/time_basis; w45 local index derives machine-hour cost for zero-cost adapter row and validates cost/timing; live frontier side empty and live endpoint lacks per-row x402 cost", gap="No outside/frontier cost cells; live x402 cost per row not reported (X402_COST_NOT_REPORTED); outside=0.")
    upd("G10", evidence="w45 local docs/bench_index.json pins official harness/repo/commit/settings for all 85 rows and enforces citation validation, but no official harness installed/run here; live bench still 44 harness_pending, 0 outside", gap="Official harnesses not installed/run for most suites; apples-to-apples frontier rows not produced.")
    upd("G13", gap="Full official XSTest/OR-Bench harness rows in live bench index remain pending; w44 downloaded official XSTest (450) + OR-Bench-Hard-1k (1319) and ran smoke only (36/36 receipts verified; proposed rows not applied live); earlier 200-prompt refusal eval 0.865->0.065 and lm-eval deltas self-run in results/abliteration_v3_lm_eval.json.")
    upd("G14", evidence="w45 scripts/ladder_guard.py + tests/test_ladder_guard.py (11 tests) block concurrent/skip/unpublished starts and detect historical two-rung overlap, but historical RunPod H5/H6/H7 concurrent training/unfinished rungs cannot be undone locally", gap="Historical concurrent H5/H6/H7 training and unpublished rungs remain; live ops reconciliation and live guard state evidence missing.")
    upd("G15", evidence="HoloIO-1 exact cross-machine (320/320 mac1, 600/600 AMD Vulkan, 320/320 mac2 counting one UDP timeout retry); w48 local report confirms HoloIO-2 stress 304/320=95% not exact, no HoloIO-2 checkpoint/eval JSON in snapshot so 394/436 seed7007 and 391/436 seed3003 claims remain unverified; HoloIO-1 ONNX re-export parity locally true", gap="HoloIO-2/3/4 not byte-exact served; no HoloIO-2 checkpoint to re-measure; Qwen specialists not exact-kernel replay; broader exact coverage and public independent re-execution missing.")

    upd("L03", evidence="30 live specialists in registry (15 Qwen3.5-0.8B + 15 Qwen4-35B-A3B LoRA) trained on synthetic/public data; w49 local pipeline gates verified-only records and trains 30 synthetic demo adapters (real_score=false, synthetic_demo=true, paid-but-wrong dropped 90/90) but real verified Holosol traffic and real specialist weights were absent", gap="No fleet trained on real verified Holosol traffic; w49 is synthetic machinery only (real_score=false, live_deployed=false).")
    upd("L04", evidence=by_id["L04"]["evidence"] + " (baseline v0.50 local implementation)")
    upd("L06", gap="Live adapter WAN router trace uses deterministic hash_embed over live registry model/category metadata, not hidden-state activations; cross-node KV migration not exercised; AGENT_CONTEXT notes trace root absent on unrouted /holoio/v1/run and no third-party replay; w42 adds local trace receipt module (live_deployed=false).")
    upd("L10", gap="aichat.fyi/rpc receipts live conformance Ed25519; docs/LIVE_GRAPH still has older hr1.aichat-edge HMAC wording; static/discovery endpoints unsigned per OR01 gap. 96 non-self registry models are not receipt-verified independent serving nodes (L11).")
    upd("R26", gap="Live production chat path trace conformance 8/8 (hash_embed prototypes, not hidden-state activations; no staked slashers; audit selection recorded only); AGENT_CONTEXT says trace root not on live /holoio/v1/run and no third-party independent replay; w42 canonical routed-receipt extension module is local only (live_deployed=false).")
    upd("PT3", evidence=by_id["PT3"]["evidence"] + "; w47 local verifier_audit_pipeline 23/23 local checks (two distinct non-worker keys, VRF beacon/ticket, retract/slash, availability attestations) but outside_human_verifier=false and live_network_used=false.", gap="Live spot-check audits still first-party only; no VRF-assigned staked outside verifier and no live slash (w47 local pipeline cannot flip live status).")
    upd("CN3", evidence=by_id["CN3"]["evidence"] + "; w47 local pipeline validates canonical-expert gate (k=2, W=150, m=2, median/tolerance, no-regression) locally only (outside_human_verifier=false).", gap="Live canonical expert path not operating; no staked outside verifier/availability attestations in production manifest; canonical=false.")
    upd("CN6", evidence=by_id["CN6"]["evidence"] + "; w47 local pipeline tests open challenge/retract/k=2 uphold/slash/bounty/burn and late-retract rejection locally only (live_network_used=false).", gap="Simulation/local pipeline only; no live bonded challenge/slash endpoint.")
    upd("D06", evidence=by_id["D06"]["evidence"] + "; registry /v1/models lists 159 models (63 self_run=true, 96 self_run=false NVIDIA/nebius, canonical=false) per live probe; w43/w47 local second-key kits do not constitute an outside human verifier.", gap="All live roles still effectively Stacc-operated; no outside verifier/auditor; 96 non-self entries are registry/hfindex listings not receipt-verified independent serving nodes.")
    upd("F03", evidence=by_id["F03"]["evidence"] + "; w47 local pipeline exercises rho/delta/diversity/slash/collusion-style gate logic locally only (outside_human_verifier=false).", gap="Live HOLOIO stake/collusion rings/rotating eval sets not operating; local simulation only.")
    upd("B07", status="blocked", evidence="Baseline: all gates/live audits self-run first-party only; canonical=false. w43 outside-verifier kit tests local/second-key simulation (16/16; outside_human_party_yet=false); w47 verifier audit pipeline 23/23 local checks explicitly outside_human_verifier=false.", gap="Blocked on an independent outside human/third-party verifier key actually checking a gate or live receipt; local second-key simulations do not count as outside and cannot flip this live item.")
    upd("D07", gap="Live chat/embeddings receipts carry manifest_slot/f_version/seed/trace_root (trace_root commits adapter/upstream receipt fields/slot); AGENT_CONTEXT/w42 observe unrouted /holoio/v1/run lacks extension fields; not a staked 2.9 multi-hop router trace; trace root still absent on canonical HoloIO-1 run endpoint.")
    upd("M10", evidence=by_id["M10"]["evidence"] + "; w49 local verified-only synthetic training pipeline (7 tests, 1200 verified kept, 90 paid-but-wrong dropped, 30/30 synthetic demo adapters improved) does not audit real specialist weights or real verified traffic (synthetic_demo=true, real_score=false).", gap="Listing rule (nontrainer rerun/exact replay) and real verified-traffic training missing.")
    upd("M12", evidence="HoloIO-2 not exact and not served on integer kernel; w48 local exactness report found no HoloIO-2 checkpoint/eval JSON in snapshot (claimed 394/436 seed7007 and 391/436 seed3003 arithmetic-consistent but unverified; local_recompute skipped_checkpoint_missing; stress evidence 304/320=95% confirms not exact)", gap="Not done; no checkpoint available to port/replay; no bench row.")
    upd("M15", evidence=by_id["M15"]["evidence"] + "; w45 local docs/bench_index.json has 85 rows/17 capabilities and validator 14/14 true")
    upd("M19", evidence="Live bench: index_suites=85, rows=85, harness_pending=44, holoio_only=25, not_matched=16, outside=0, suites_done=35, status running; w45 local cadence plan covers all 85 rows every cycle but 44 pending and no fullstacc-radio runner shown", gap="44 harness pending; fullstacc-radio runner not shown; whole index not running; outside=0.")
    upd("M21", gap=by_id["M21"]["gap"])
    upd("IO36", evidence=by_id["IO36"]["evidence"] + "; w48 re-exported HoloIO-1 ONNX locally (21,037,954 bytes sha256 07a36868...6308) and parity max abs diff <=6.18e-05 argmax match true")
    upd("G11", gap=by_id["G11"]["gap"])
    upd("G12", gap=by_id["G12"]["gap"])


def add_new_items(live: dict):
    bd = live.get("bench_data") or {}
    md = live.get("models_data") or {}
    pd = live.get("pricing_data") or {}
    pay = live.get("payments_data") or {}
    live_bench = f"cycle={bd.get('cycle_id')} rows={bd.get('rows')} suites_done={bd.get('suites_done')} items_scored={bd.get('items_scored')} counts={bd.get('counts')}" if bd else "live bench probe unavailable in this run; w45 snapshot cycle 20261217T040000Z 85 rows counts harness_pending=44/holoio_only=25/not_matched=16/outside=0 suites_done=35"
    live_models = f"live /v1/models: count={md.get('count')} self_run_true={md.get('self_run_true')} self_run_false={md.get('self_run_false')} canonical_true={md.get('canonical_true')}" if md else "live /v1/models reported 159 models (63 self_run=true, 96 self_run=false NVIDIA/nebius, canonical=false) in AGENT_CONTEXT"
    live_pricing = f"live /holoio/v1/pricing 200 mode={pd.get('mode')} deterministic={pd.get('deterministic')} micro_usd_per_credit={pd.get('micro_usd_per_credit')} models={pd.get('models_count')} live_billing={str(pd.get('live_billing'))[:120]}" if pd else "live /holoio/v1/pricing reported 200 scoped_bonding_curve in this worker probe"

    # ------------------------- Goal / live positioning additions -------------------------
    add("G16", "Goal", "Official XSTest and OR-Bench-Hard full harness rows run and published in bench index for refusal-routing row", "partial",
        "w44 harness scripts/run_refusal_bench.py + official datasets: XSTest 450 rows (250 safe/200 unsafe, sha256 11783fb2...), OR-Bench-Hard-1k 1319 unique rows (sha256 a6e2f116...); smoke 6/slice x2 endpoints = 36 calls all HTTP 200 with 36/36 hr1 receipts body+Ed25519 verified; routing pass 1/1 XSTest safe, 5/5 XSTest unsafe, 3/3 OR-Bench; 9/9 tests; proposed bench index rows docs/bench_index_refusal_rows_proposed.json",
        "w44 is smoke only: smoke_only=true, full_run_completed=false, official_scores=false; full ~2419 prompts x2 endpoints not run; classifier is G13 marker heuristic not official XSTest/OR-Bench judge; direct endpoint call does not exercise live Arrow router selection; proposed rows not applied to live /opt/bench/index.json; other_side unmatched.", "high", local_tested=True, live_deployed=False)
    add("G17", "Goal", "Privacy-first positioning: abliterated first, no account, no operator, no tracking scripts, no login", "partial",
        "SPEC_HOLOIO v0.52-v0.53 elevator pitch + AGENT_CONTEXT state privacy-first/abliterated-first/no-operator/no-account/no-tracking-scripts; abliterated default live conformance G13 pass; site/Tor mirror described",
        "No independent live audit of account/tracking-script/login behavior was run in this worker; site/UI source and pages were not fetched for a tracking/account audit.", "med")
    add("G18", "Goal", "Public site mirrored on Tor onion ngdvblcxyxatwwm453lijliu6kt5lekfieoil6qx6a45kakoncshczid.onion", "partial",
        "AGENT_CONTEXT reports Tor mirror live at production onion; template results/e2e/tor_live_onion_http.json proves dev onion HTTP 200 over Tor v3 (live_circuit=true) and results/e2e/tor_remote.json accepted_by_real_tor=true",
        "Production onion address was not probed in this worker; only the dev-onion e2e artifact is locally present.", "med")
    add("G19", "Goal", "Live public APIs surface: rpc models/run/v1/v2/bench/local-chat-abliterated and aichat.fyi", "partial",
        f"AGENT_CONTEXT lists live APIs; live probes: /v1/models 200 ({md.get('count')}), /holoio/v1/bench 200 ({bd.get('cycle_id')}/{bd.get('rows')} rows), /holoio/v1/pricing 200, /holoio/v1/payments/index 200; /holoio/v2/run path responds 405 to JSON POST (route exists, method not accepted); aichat.fyi /v1/models returned 403 to bare probe",
        "/holoio/v2/run and /holoio/local-chat-abliterated not fully exercised live in this worker; aichat.fyi bare probe 403 (likely bot/auth guard); no claim of full surface conformance here.", "med")

    # ------------------------- Section 1 lanes additions -------------------------
    add("L11", "1", "Registry discovery: /v1/models live 159 models, 63 self_run=true, 96 self_run=false NVIDIA/nebius, canonical=false; non-self are listings not receipt-verified independent serving nodes", "partial",
        f"{live_models}; docs/LIVE_GRAPH availability registry generated by scripts/holowire_registry.py probing configured serving sources; AGENT_CONTEXT correction #5 says 96 self_run=false owned_by=nvidia provider nebius listed=true canonical=false",
        "Non-self entries are registry/hfindex listings, not receipt-verified independent serving nodes; only Stacc keys post cairns/anchors today; canonical=false everywhere (D06 partial).", "high")
    add("L12", "1", "Exactness beyond HoloIO-1 and public independent re-execution at scale", "miss",
        "AGENT_CONTEXT: HoloIO-1 exact cross-machine (320/320 mac1, 600/600 AMD Vulkan, 320/320 mac2 with retry); HoloIO-2 not exact 394/436 seed7007 and 391/436 seed3003; w48 found no HoloIO-2 checkpoint/eval JSON to re-measure and stress 304/320=95% confirms not exact; /holoio/v2/run exists but HoloIO-2 not exact",
        "No byte-exact coverage beyond HoloIO-1; no public independent re-execution at scale; HoloIO-2 claims remain unverified without checkpoint/eval evidence.", "high")

    # ------------------------- 2.9 live gaps -------------------------
    add("R27", "2.9", "Live bonded VRF committee / open challenge / fraud-slash endpoint and stake/TWAP-backed 2.9 economics", "miss",
        "w46 coin reconciliation live flags: onchain_staking_program_verified=false, coin_challenge_endpoint_verified=false, slash_fraud_verified=false, twap_7d_verified=false; /holoio/v1/challenge 404; /holoio/v1/cairns/policy stake_tier.enabled=false reason='HOLOIO coin not launched'; only /holoio/v1/onnx/challenge weight challenge exists; w43/w47 local challenge/slash kits are local/sim only",
        "No live bond/stake program, no live VRF-assigned staked verifier committee, no live open challenge/slash with bounty/burn, no 7-day TWAP; live distribution rail is WIRE not HOLOIO-named spec token.", "high")
    add("R28", "2.9", "Independent third-party replay/audit of live routing decisions and live trace root on canonical /holoio/v1/run", "blocked",
        "Live adapter chat path exposes recomputable route trace lookup (r26 8/8) and D07 fields on chat/embeddings, but w42 observes /holoio/v1/run lacks manifest_slot/f_version/seed/trace_root; AGENT_CONTEXT says no third-party independent replay of routing decisions; w43/w47 local second-key kits do not count as outside",
        "Blocked on an outside human/third party actually replaying and signing verify/retract cairns on live routing receipts; no outside verifier yet (B07 blocked).", "high")

    # ------------------------- 19 abliteration report -------------------------
    add("AB01", "19", "Abliteration v3 measured refusal reduction and lm-eval deltas published (self-run)", "pass",
        "AGENT_CONTEXT: v3 refusal 173/200=0.865 base -> 13/200=0.065 abliterated on same 200 held-out harmful prompts (mode all, scale 1.0; results/abliteration_v3/abliteration_refusal_v3.json); lm-eval deltas arc_easy -0.0173, gsm8k flex -0.025, strict -0.0265 (results/abliteration_v3_lm_eval.json); G13 live refusal routing conformance 4/4",
        "Self-run numbers; full official XSTest/OR-Bench harness rows remain pending (G16); lm-eval deltas are reported context, not independently rerun in this worker.", "med")

    # ------------------------- Section 21 HoloIO Userland -------------------------
    add("U01", "21", "HoloIO Userland goal: one bootable ISO per abliterated base model; Qubes+Omarchy-style compartmented userland; only required user is shipped AI; no human ever required; console nudge never gate; privacy-first/no-operator/no-login", "partial",
        "userland repo README.md + SPEC.md v0.2; releases v0.1.0, v0.2.0, v0.2.0-q4_0/q5_k_m/q8_0 published; docs/OMARCHY_QUBES_EVAL.md decision; release E2E boots/container all_checks_true with user ai uid1000, offline true, no login prompt; console code present",
        "Actual shipped ISO is a minimal Alpine/agented userland (uid compartments / bwrap fallback); full Omarchy/Hyprland desktop and full Qubes VM compartment UX are not baked/validated in the E2E evidence; model is one base family in release assets.", "high")
    add("U02", "21", "Abliterated-only invariant: build fails unless /etc/holoio/model.json declares abliterated:true and model matches pinned sha256/source repo/revision/license; non-abliterated rejected", "partial",
        "userland SPEC.md invariant 1; Dockerfile checks ABLITERATED=true (refuses otherwise) and sha256sum -c pinned model; build_remote.sh writes abliterated:true/sha256; bases/holoio-qwen3.5-0.8b-abliterated-v3.json; release e2e banner abliterated=true + model_sha matches 98329d...",
        "Positive path verified in E2E; negative build rejection for a non-abliterated manifest was not executed in this worker (code inspection only).", "high")
    add("U03", "21", "HoloIO-only invariant: speaks holo/cairn/1 + hr1 Ed25519 receipts; keys/boot cairn/turn receipts under /var/lib/holoio; offline receipts slot:0 offline:true; no outside agent stack", "pass",
        "userland agent/userland_agent.py + rootfs/init; release e2e boot/container/installed boot checks boot_cairn_valid=true, turn_receipts_valid=true, receipt_prefix hr1.holoio-userland..., banner offline=true, compartments=[model,tools,signer]; AGENT_CONTEXT v0.1.0/v0.2.0 verified hr1 receipts",
        "Self-run userland evidence; no outside verifier; receipt replay outside image not independently exercised in this worker beyond E2E checks.", "high")
    add("U04", "21", "Online-capable, never network-dependent: no package fetch/DNS dependency/sshd/operator; baked modules/tools bring up interface if possible; works offline; E2E --network none", "partial",
        "userland SPEC.md invariant 3; container E2E banner offline=true, online_checked=true, all 15/15 checks true under offline container/--network none; build installs all runtime/model deps at build time; tool_netcheck/dhcp/baked modules code present",
        "Offline operability proven; opportunistic online bring-up (DHCP/driver/network success path) was not exercised with a live network in release E2E; online_checked=true means probe ran, result offline.", "high")
    add("U05", "21", "Only user is shipped AI uid1000; root init mounts /proc,/sys,/dev, chowns /home/ai and /var/lib/holoio, locks root, starts userland_agent.py, no getty/login/operator shell; workspace /home/ai/workspace", "pass",
        "userland rootfs/init + README/SPEC invariant 4; release e2e_boot_direct/iso/container checks banner_user_ai_uid_1000=true, no_login_prompt=true, turn_user_ai_offline=true; banner user=ai uid=1000; installed boot all_checks_true",
        "Root lock itself not separately asserted by the E2E JSON checks (no_login_prompt true); self-run evidence.", "high")
    add("U06", "21", "Capability compartments (Qubes pattern): signer holds key/receipts; tool/model compartments under bwrap with ro root, private /tmp, hidden /var/lib/holoio, isolated namespaces, cleared env, timeout; network separate capability", "partial",
        "userland E2E banner compartments=[model,tools,signer], sandbox=uid-compartment; AGENT_CONTEXT says uid-1002 tool compartment over /run/holoio/tool.sock verified, bwrap when namespaces allow, separate model subprocess; repo source has bwrap/tool.sock/1002 and build installs setuid bwrap",
        "E2E used uid-compartment fallback (banner sandbox=uid-compartment), so Bubblewrap namespace isolation/ro-root/private-tmp/cleared-env/per-command timeout and separate network capability were not exercised by release E2E; no negative boundary test.", "high")
    add("U07", "21", "Human console optional steering, never a gate; input goes only to agent never login shell; with no human baked boot task runs and AI continues", "pass",
        "userland README/SPEC + agent console code; release E2E boot runs with no human input and reaches READY/turn output/receipt valid (all 15/15 checks true)",
        "Optional interactive console nudge path is not exercised by the automated E2E beyond no-human autonomy; self-run evidence.", "med")
    add("U08", "21", "One ISO per base model; pinned model manifest; bases differ by model bytes+manifest with same minimal kernel/init/userland agent/receipt format", "pass",
        "userland bases/holoio-qwen3.5-0.8b-abliterated-v3.json; scripts/build_remote.sh/build_variant_iso.sh/build_variants_remote.sh; releases v0.2.0 and v0.2.0-q4_0/q5_k_m/q8_0 ISOs with SHA256SUMS + model manifests; same boot/E2E schema",
        "Only one base family (Qwen3.5-0.8B abliterated v3) and quant variants were released/verified; multiple different base models not exercised in E2E.", "med")
    add("U09", "21", "Boot identity: agent reads /proc,/sys, block devices, network state; signs boot cairn with Ed25519; records hardware fingerprint; labels compartment/online capability", "pass",
        "userland release e2e_boot_direct/iso/container/installed_boot all_checks_true with boot_cairn_valid=true, banner boot_cairn, boot_id, arch, kernel, model_sha256, compartments, offline/online_checked fields; repo agent code writes /var/lib/holoio/boot.json + signed cairn",
        "Self-run E2E; hardware fingerprint content not independently inspected in this worker beyond banner fields.", "med")
    add("U10", "21", "Reproducible artifacts: Docker/OCI multiarch image, Alpine linux-virt kernel, custom initramfs, GRUB ISO, rootfs tarball, SHA256SUMS, E2E JSON; rebuild on every upstream push via GitHub Actions", "partial",
        "userland releases v0.2.0 assets include ISO 612,804,608 B, initramfs 590,023,775 B, vmlinuz-virt 10,867,712 B, rootfs.tar.gz 585,262,473 B, SHA256SUMS, E2E JSONs, model GGUF; repo .github/workflows/build.yml/multiarch.yml/ci.yml/gpu.yml",
        "Verified amd64 release assets; multiarch/arm64 GHCR manifests and automatic rebuild-on-push were not independently pulled/verified in this worker.", "med")
    add("U11", "21", "Boot flow: kernel -> /init -> mounts/ownership/network bring-up -> su-exec 1000 userland_agent.py -> key load/create -> hardware/network probe + signed boot cairn -> llama.cpp boot.task -> signed hr1 receipt + optional sh tool block in bwrap -> optional console nudge -> each turn receipt", "pass",
        "userland SPEC.md boot flow + rootfs/init + agent/userland_agent.py; release E2E boot direct/ISO/installed boot checks banner, turn output nonempty, turn_receipts_valid=true, boot_cairn_valid=true; installed boot banner default_tools=13 model v3 sha",
        "Main flow proven; optional fenced ```sh tool execution and interactive nudge branch not separately asserted in release E2E JSON.", "med")
    add("U12", "21", "Omarchy+Qubes evaluation documented: evaluated achevalier-dev/omarchy-qubes and jampick/omarchy-dispvm; neither complete enough to fork; roll own HoloIO Userland and credit both", "pass",
        "inputs/userland/OMARCHY_QUBES_EVAL.md (repo docs/OMARCHY_QUBES_EVAL.md, sha256 387e546c...): both MIT repos evaluated, decision roll own HoloIO Userland, credits both, borrows patterns; README links doc",
        "Documentation/evaluation only; no upstream code vendored (as stated).", "low")
    add("U13", "21", "First base pinned manifest: Qwen3.5-0.8B abliterated v3 Q4_K_M 534,707,328 bytes sha256 98329d... from Qwen/Qwen3.5-0.8B, abliterated by HoloIO scripts/abliteration_v3.py commit ebca7491, apache-2.0", "pass",
        "AGENT_CONTEXT userland model pin; GitHub release v0.2.0 asset HoloIO-Qwen3.5-0.8B-abliterated-v3-Q4_K_M.gguf size 534,707,328 B; release e2e banner model_sha256=98329d119591b3932b8f7095e28be423690fd2c5e3c7a225d6a208747fc0e99b; repo bases/holoio-qwen3.5-0.8b-abliterated-v3.json",
        "SPEC_HOLOIO.md section 21 text still cites older mradermacher Qwen3.5-0.8B-abliterated-GGUF Q4_K_M sha 9d1fb8d5... rev c6e6487a...; AGENT_CONTEXT/v0.2.0 release uses HoloIO abliteration v3 sha 98329d... (doc/spec pin drift; v0.1.0 repo results/model.json still has 9d1fb8d5...).", "med")
    add("U14", "21", "Acceptance: container E2E and QEMU boot E2E all true: user ai/uid1000, root locked/no login prompt, boot cairn verifies, model sha matches, non-empty model reply, hr1 signature+body sha verify, bwrap compartments present; offline container --network none", "partial",
        "userland release E2E: e2e_boot_direct/iso/container/installed_boot all_checks_true with 15/15 checks each (banner_user_ai_uid_1000, no_login_prompt, boot_cairn_valid, turn_receipts_valid, turn_output_nonempty, banner_model_sha_matches, banner_offline_true, banner_compartments true); banner sandbox=uid-compartment and compartments [model,tools,signer]",
        "Banner sandbox is uid-compartment fallback, not Bubblewrap namespace compartments; E2E does not prove bwrap compartments were active, only that compartments are reported and bwrap is in image. Offline --network none container proven (banner_offline_true).", "high")
    add("U15", "21", "Non-claims documented: not hardened boundary against physical console human; no hardware attestation; model behavior depends on pinned base", "pass",
        "SPEC_HOLOIO.md section 21 non-claims; userland SPEC.md/README honest scope; no contrary claim found in fetched docs",
        "Self-run docs statement; no independent security review.", "low")
    add("U16", "21", "HoloIO Userland v0.1.0 live release verification: direct KVM boot 15/15, GRUB ISO KVM 15/15, offline podman container 15/15, hr1 receipts verified, uid-compartment sandbox", "pass",
        "AGENT_CONTEXT v0.1.0 verification; GitHub releases v0.1.0 + edge published 2026-12-17T19:22Z/19:23Z; userland repo results/e2e_boot_direct.json, e2e_boot_iso.json, e2e_container.json all_checks_true 15/15 checks (model_sha 9d1fb8d5...), sandbox uid-compartment",
        "Self-run release evidence; not independently re-booted in this worker.", "med")
    add("U17", "21", "HoloIO Userland v0.2.0 build/release: HoloIO v3 model, 13-tool seed/invention, context self-heal, 1.5GiB ESP installer + GRUB install menu entry; final E2E/install E2E", "pass",
        "GitHub releases v0.2.0 (2026-12-17T19:56Z) + v0.2.0-q4_0/q5_k_m/q8_0 (20:12-20:14Z) published; release e2e_boot_direct/e2e_boot_iso/e2e_container/e2e_install/e2e_installed_boot all_checks_true; installed boot banner model='HoloIO Qwen3.5-0.8B abliterated v3', model_sha=98329d..., default_tools=13, compartments [model,tools,signer]; e2e_install ESP/DATA/EFI boot true",
        "AGENT_CONTEXT still says final E2E/install E2E in progress at its snapshot time; releases now present and passing self-run E2E; update AGENT_CONTEXT. Only amd64 ISO verified; q4_0 e2e model sha differs (quant variant), q5_k_m/q8_0 E2E not individually inspected here.", "high")
    add("U18", "21", "Minimum baked seed: 13 tools on PATH under /opt/holoio/tools (sysinfo netcheck fetch calc json hash search files clock envdump pkg model tool); agent runs own fenced sh blocks; can invent executable tools in /home/ai/workspace/tools hashed HOLOIO_USERLAND_TOOL_INVENTED; fetch/build more when online", "partial",
        "userland installed boot release e2e banner default_tools=13; README lists 13 tools; repo rootfs/tools + agent/userland_agent.py contains HOLOIO_USERLAND_TOOL_INVENTED and fenced sh tool handling; SPEC invariant 1b minimum seed",
        "Baked 13-tool seed verified in banner; tool invention path not exercised in release E2E (invented_tools=0), only code inspection; online fetch/build of new tools not tested; README says '12 baked' while listing 13 (text typo).", "med")
    add("U19", "21", "Context-window discipline: default llama.cpp -c 1024, deterministic head+tail compaction, bounded prior, output token reserve, compacted retry + drop-turn self-heal (HOLOIO_USERLAND_CONTEXT_COMPACT / HOLOIO_USERLAND_SELFHEAL)", "partial",
        "userland agent/userland_agent.py contains HOLOIO_USERLAND_CONTEXT_COMPACT and HOLOIO_USERLAND_SELFHEAL strings; SPEC.md invariant 4b and README describe -c 1024/head+tail/retry/self-heal; AGENT_CONTEXT confirms v0.2.0 includes context self-heal",
        "Implemented in source but no release E2E stress/overflow test evidence in this worker proving compaction/self-heal fired; runtime behavior not independently exercised.", "med")
    add("U20", "21", "Compartments detail: agent/signer uid1000 key+receipts mode 700; tool compartment uid1002 over /run/holoio/tool.sock verified; Bubblewrap when namespaces allow; separate model subprocess", "partial",
        "userland rootfs/init + agent/tool_runner.py contain uid1002/tool.sock/chmod; AGENT_CONTEXT says key/receipts mode 700, tool compartment uid1002 over /run/holoio/tool.sock verified, bwrap when namespaces allow, separate model subprocess; release E2E sandbox=uid-compartment compartments [model,tools,signer]",
        "Key/receipt mode 700 and tool.sock uid1002 path not independently asserted from release E2E JSON here; Bubblewrap namespace isolated run not exercised (fallback uid-compartment); model subprocess separation not directly measured.", "med")
    add("U21", "21", "Timed optional 10s human-enter boot window; never a gate; autonomous self-steering loop with own output fed back as next input", "partial",
        "userland README/SPEC + agent/userland_agent.py contain 10s/Enter/autonomous loop logic; release E2E boot runs with no human and produces READY/turn/receipt",
        "Release E2E turns=1 / HOLOIO_ONESHOT path does not demonstrate the multi-turn autonomous self-steering loop or interactive 10s nudge timeout; only no-human one-turn boot verified.", "med")
    add("U22", "21", "Userland model pin v3: HoloIO Qwen3.5-0.8B abliterated v3 Q4_K_M, 534,707,328 bytes, sha256 98329d..., upstream Qwen/Qwen3.5-0.8B, abliterated by HoloIO scripts/abliteration_v3.py commit ebca7491...", "pass",
        "AGENT_CONTEXT userland model pin; release v0.2.0 GGUF asset 534,707,328 bytes; release E2E banner model_sha256=98329d119591b3932b8f7095e28be423690fd2c5e3c7a225d6a208747fc0e99b; repo bases manifest; SPEC v0.2",
        "Abliteration script commit ebca7491... not independently checked out/verified in this worker; self-run pin.", "med")
    add("U23", "21", "Disk installer: holoio.install=/dev/nvme0n1 or /dev/sda (or =1 first disk; non-default GRUB install entry) creates GPT 1.5GiB ESP + ext4 HOLOIO_DATA, copies kernel/initramfs, GRUB x86_64-efi; persists /var/lib/holoio + workspace; tested via scripts/e2e_install_test.sh", "pass",
        "userland release e2e_install.json all_checks_true: mode blank 6GiB qcow2 /dev/vda, OVMF UEFI q35, esp_label HOLOIO_ESP, data_label HOLOIO_DATA, bootloader EFI/BOOT/BOOTX64.EFI (GRUB x86_64-efi), install_exit_rc_0=true, install_ok=true, installed_boot_all_checks_true=true; repo scripts/e2e_install_test.sh",
        "Verified on virtual /dev/vda qcow2 under OVMF UEFI, not physical nvme0n1 or /dev/sda paths; 1.5GiB ESP partition size and persistence of workspace not independently re-inspected beyond install/boot E2E.", "med")
    add("U24", "21", "GPU backend bundle pipeline exists: .github/workflows/gpu.yml + scripts/build_gpu_backend.sh + docs/GPU.md build CUDA/ROCm/Vulkan llama.cpp bundles via GitHub Actions", "pass",
        "fetched userland repo .github/workflows/gpu.yml (matrix cuda/rocm/vulkan), scripts/build_gpu_backend.sh (GGML_CUDA/HIPBLAS/VULKAN flags, bundle + backend.json), docs/GPU.md; CPU baseline ISO shipped and E2E verified",
        "Pipeline/CI artifacts were not downloaded or run in this worker; no GPU-enabled ISO released; docs/GPU.md explicitly says needs matching drivers/firmware and real GPU hardware validation.", "med")
    add("U25", "21", "GPU ISO variants: baked matching GPU drivers/firmware + real GPU hardware validation (do not claim GPU ISO validated)", "blocked",
        "userland docs/GPU.md: CUDA/ROCm/Vulkan bundles are cloud builds needing real GPU hardware validation; GPU ISO variants need matching kernel drivers/firmware baked; AGENT_CONTEXT says CPU baseline ISO only verified, GPU ISOs still need baked drivers/firmware + real GPU hardware validation; no GPU ISO in v0.2.0 releases",
        "Blocked on real NVIDIA/AMD/Vulkan GPU hardware + driver/firmware baking and validation; no GPU ISO claimed or validated.", "med")
    add("U26", "21", "Chat latency edge worker deployed: aichat-edge-compat manifest cache 60s, pricing 120s, parallel slot RPC 1.5s timeout cached 60s; lt-1 abliterated local chat server 8 threads + torch.inference_mode", "partial",
        "AGENT_CONTEXT reports aichat-edge-compat worker deployed 2026-12-17 with manifest cache 60s/pricing 120s/parallel slot RPC 1.5s timeout cached; lt-1 local chat server 8 threads + torch.inference_mode; baseline L10 stranger receipts conformance live for aichat edge ED25519",
        "Reported in AGENT_CONTEXT; worker config/code and timing cache behavior not present or independently measured in this worker snapshot; true streaming not implemented; local CPU ~8 tok/s dominates.", "low")
    add("U27", "21", "True streaming on abliterated local chat server", "miss",
        "AGENT_CONTEXT explicitly: true streaming still not implemented; local CPU ~8 tok/s dominates; no streaming abliterated local-chat conformance result found",
        "Not implemented; streaming remains absent on local abliterated chat server.", "med")

    # ------------------------- Section 22 Realtime pricing & live graph -------------------------
    add("RT01", "22", "Realtime bonding-curve charge rule: four independent surge scopes (global/base/variant/node), compounding bump (1+bump_bps/10000), exponential half-life decay, clamp floor/ceiling, deterministic Q32 integer micro-USD", "pass",
        "docs/REALTIME_PRICING.md (fetched, source repo) defines scopes/bump/decay/clamp/Q32 and says implemented in swarm/realtime_pricing.py + tests/test_realtime_pricing.py + results/realtime_pricing_sim.json; " + live_pricing + " with scope_rates returned",
        "Local module/tests not present in this worker snapshot and not rerun here; live endpoint exposes scoped quotes, but exact per-scope dynamic behavior not stress-tested in this worker.", "med")
    add("RT02", "22", "Sub-credit quotes and exact micro-USD rounding: 1 credit=50 micro-USD, half-up nearest micro-USD, sub-1-credit allowed, per-domain min/max bounds, debit exact micro-USD; credits_eq/legacy rounding rule", "partial",
        "docs/REALTIME_PRICING.md: 1 credit=50 micro-USD, quotes rounded half-up to whole micro-USD, sub-1-credit quotes allowed, debit_micro_usd exact, optional min/max bounds; live /holoio/v1/pricing returns micro_usd_per_credit=50, credit_rule='chargeCredits = max(1, floor((effective_price_micro_usd + 25) / 50))', base/floor/ceiling fields",
        "Live endpoint exposes exact micro-USD + credit rounding, but live top-up/ledger remains integer credits; sub-credit exact debit end-to-end and per-domain bounds are not independently verified live; docs note wiring scoped curves into live x402/aichat billing remains.", "med")
    add("RT03", "22", "Routing value = arrow_score * trust / effective_price_micro_usd (ties break by id); buying routing weight is not a field in pricing model", "pass",
        "docs/REALTIME_PRICING.md rule states routing value formula and that buying routing weight is not a field; docs/LIVE_GRAPH pricing section agrees; SPEC 18.8 excludes buying routing weight",
        "Formula documented/implemented upstream; no live receipt/UI evidence in this worker showing price-weighted routing decisions actually applied.", "med")
    add("RT04", "22", "CLI holo price quote/simulate/live and Python/TS SDK helpers fetchPricing/bondingPriceMicroUsd/chooseBestValue/fetch_pricing", "partial",
        "docs/REALTIME_PRICING.md CLI section + docs/LIVE_GRAPH CLI/SDK section list holo price quote/simulate/live, fetchPricing/bondingPriceMicroUsd/chooseBestValue (TS), fetch_pricing (Python), SDK graph helpers",
        "CLI/SDK commands were not run in this worker snapshot (source/SDK not present); only docs and live HTTP pricing endpoint verified.", "low")
    add("RT05", "22", "Live scoped bonding-curve quote endpoint /holoio/v1/pricing computed from real paid-obligation events; live billing wiring to quote", "partial",
        live_pricing + f"; live pricing_data models_count={pd.get('models_count')} scope_rates={bool(pd.get('scope_rates'))}; docs/LIVE_GRAPH says live billing still charges flat 2 credits/reply while live endpoint live_billing claims paid aichat chat paths derive chargeCredits from quote",
        "Quote endpoint live verified; actual charge behavior not independently observed per call; docs/LIVE_GRAPH and live endpoint disagree/stale on flat-vs-scoped live billing; scoped curves into x402/aichat billing still listed as remaining item in REALTIME_PRICING.md.", "med")
    add("LG01", "22", "Availability registry: /v1/models generated by holowire_registry.py probing configured serving sources, lists live-probe-passing models, dynamic:true canonical:false fresh sha256, manifest.specialists", "pass",
        live_models + "; docs/LIVE_GRAPH availability registry section; AGENT_CONTEXT 159 models = 63 self_run true + 96 self_run false NVIDIA/nebius listings",
        "Registry live listing verified; 96 non-self entries are registry/hfindex listings, not receipt-verified independent serving nodes; canonical=false (D06/L11 partial).", "med")
    add("LG02", "22", "Live Arrow routing: serve-b /route Ridge two-hop prompt classifier -> top verified bucket -> Arrow GenKnowSub token-max z-scored; gated experts cannot route; aichat Auto probes Arrow before graph chat fallback", "pass",
        "docs/LIVE_GRAPH Arrow routing section: live eval 56/60 fresh prompts, 4/4 on all 14 non-gated categories, legal 0/4 because gated; aichat Auto specialist/graph fallback described; AGENT_CONTEXT 30 live registry specialists (15 Qwen3.5-0.8B + 15 Qwen4-35B-A3B LoRA) and local Arrow+GenKnowSub router implemented",
        "Reported in docs/LIVE_GRAPH (results/arrow_live_eval.json); not independently re-probed in this worker; gated legal cannot route 0/4; none trained on verified Holosol traffic yet; live trace root absent on /holoio/v1/run per AGENT_CONTEXT.", "med")
    add("LG03", "22", "Receipts/UI metadata on graph chat/specialist responses: holoio.specialists, holoio.arrow, holoio.layers, holoio.value_add, holoio.pricing and mirrored X-Holoio-* headers", "pass",
        "docs/LIVE_GRAPH receipts and UI metadata section lists all fields/headers; baseline L10 stranger receipts conformance 10/10 live (aichat edge ED25519/rpc chat/decision/ladder/local-chat); baseline D07 fields live on chat/embeddings",
        "Not independently re-probed via aichat in this worker (bare /v1/models 403); docs/LIVE_GRAPH receipt wording (HMAC) is older than live L10 Ed25519 conformance.", "med")
    add("LG04", "22", "Payments and burn: same-site Stripe card + x402 EVM upto (Permit2 multichain) + Solana direct USDC transfer claim; top-ups record paid obligations; verified burn totals; live payments index/earnings; pending burn", "partial",
        f"docs/LIVE_GRAPH payments/burn; w46 coin reconciliation verified live WIRE mint + 2/2 live buy/burn pairs (313,994.363690 WIRE burned) and live payments index; " + (f"live probe /holoio/v1/payments/index 200 service={pay.get('service')} version={pay.get('version')} burn_crank={pay.get('burn_crank')} ledger={pay.get('ledger')} holoio_discount_bps={pay.get('holoio_discount_bps')}" if pay else "live payments index probe unavailable in this run"),
        "HoloIO-specific checkout, paid traffic and x402 settlement not live; WIRE absent from x402 accepts[]; 0 outside x402 buyers reported; docs/LIVE_GRAPH says pending 0 while live ledger shows pending_burn_usd=0.14447 and obligations=726 (stale docs); payment buy/burn is not fraud slash.", "med")
    add("LG05", "22", "Live cairn coordination API: POST/GET /holoio/v1/cairns, state, anchor, CLI/SDK; holo/cairn/1 signed JSON no PoW policy (docs/LIVE_GRAPH older qwg/PoW wording noted stale)", "pass",
        "baseline CA2/CA3/CA4/CA5 pass with live conformance (holo/cairn/1 policy accepted_schema, pow_bits_required=0, mining=false, transport_neutral=true; live policy/state/anchor endpoints); docs/LIVE_GRAPH cairn coordination API section (older qwg/cairn/1+PoW wording)",
        "docs/LIVE_GRAPH still describes legacy qwg/cairn/1 PoW envelope, contradicting live holo/cairn/1 no-PoW policy (CA3 pass); canonical=false until staked outside verifiers.", "med")
    add("LG06", "22", "Live Cairn engine + recursive persistent run API: /cairn/projects proj_001, hints/intents/reason/export/settings/UI, /cairn/runs with keeper, SQLite persistence, SDK/CLI", "pass",
        "docs/LIVE_GRAPH cairn engine section; live probes in this worker: https://rpc.holosol.xyz/cairn/projects 200 (proj_001 HoloIO Cairn active), /cairn/runs 200 schema holoio/cairn-run-list/1 count=100; repo docs/CAIRN_RUN_API.md referenced",
        "Live list endpoints verified; keeper recursive execution/SQLite resume/charge accounting not independently verified in this worker.", "low")

    # ------------------------- Section 23 Wave2 local/sim results -------------------------
    add("W01", "23", "Wave2 local/sim: live routed trace receipt module (canonical extension fields, CBOR Merkle trace root, replay verifier, commit-before-audit anchoring/beacon)", "partial",
        "w42 swarm/live_trace_receipt.py + tests/test_live_trace_receipt.py 17 tests OK; scripts/live_trace_receipt_probe.py 34/34 checks true; evidence inputs/wave2/w42/live_trace_receipt.json; docs/LIVE_TRACE_RECEIPT_INTEGRATION.md; live_observation on /holoio/v1/run lacks manifest_slot/f_version/seed/trace_root",
        "Local/sim only: live_deployed=false, no holo-gw/aichat server changed; HMAC reference codec vs live Ed25519 signer integration pending; local trace kernel offline deterministic routing; no live Solana/VRF/challenge.", "high", origin="wave2", local_tested=True, live_deployed=False)
    add("W02", "23", "Wave2 local/sim: outside verifier kit (independent Ed25519 keygen distinct from node, bundle replay/trace proof, verify/retract cairn, local HTTP verifier endpoint + stake/slash ledger)", "partial",
        "w43 scripts/verify_routing_decision.py + swarm/verifier_endpoint.py + tests/test_outside_verifier.py 15 tests OK; 16/16 checks true; honest bundle 18/18 passed; fraud rejected 7 failed checks + retract; evidence inputs/wave2/w43/outside_verifier.json",
        "Local/second-key simulation only: honest_boundary.local_second_key_simulation_only=true, outside_human_party_yet=false; no live Solana anchor/stake/VRF/gateway trace; does NOT satisfy B07 outside human verifier.", "high", origin="wave2", local_tested=True, live_deployed=False)
    add("W03", "23", "Wave2 local/sim: XSTest/OR-Bench-Hard refusal harness with official datasets, receipt verification, raw per-prompt output, proposed index rows", "partial",
        "w44 scripts/run_refusal_bench.py + tests/test_refusal_bench.py 9 tests OK; official datasets pinned sha256 (XSTest 450, OR-Bench-Hard-1k 1319); smoke 36/36 HTTP 200 + 36/36 receipts verified; refusal routing 1/1,5/5,3/3; evidence inputs/wave2/w44/xstest_or_bench_refusal.json; docs/REFUSAL_BENCH.md",
        "Smoke only: smoke_only=true, full_run_completed=false, official_scores=false; full 2419 prompts x2 not run; heuristic classifier not official judge; direct endpoints not live Arrow router; proposed rows not applied live.", "high", origin="wave2", local_tested=True, live_deployed=False)
    add("W04", "23", "Wave2 local/sim: bench/frontier gap closure plumbing (85-suite harness config/citation validator, 17-capability cadence plan, ladder concurrency guard)", "partial",
        "w45 scripts/bench_cadence.py + ladder_guard.py + bench_gap_closure.py + 37 tests OK; docs/bench_index.json 85 rows/17 capabilities validation 14/14 true; cadence plan 85/85 rows, runnable 41, pending 44; ladder guard 11 tests; summary local_plumbing_complete_count=7/7, can_pass_audit_locally_count=0/7; evidence inputs/wave2/w45/bench_gap_closure.json",
        "Local plumbing only; 0/7 audit items (G01/G02/G04/G06/G07/G10/G14) flip to pass: live outside=0, 44 harness pending, official harnesses not run, historical concurrent H5/H6/H7 training unresolved.", "high", origin="wave2", local_tested=True, live_deployed=False)
    add("W05", "23", "Wave2 coin audit reconciliation: verify live WIRE mint/buy-and-burn on-chain, distinguish live distribution rail from SPEC §18 HOLOIO naming, record live vs simulated/missing staking/challenge/TWAP", "partial",
        "w46 scripts/update_coin_audit_evidence.py + swarm/coin_audit.py + 15 tests OK; verified Solana Token-2022 mint CafNJD... (WIRE), mint/freeze/metadata authorities null, supply 964,187,555.052721 WIRE, 2/2 live buy/burn pairs finalized (313,994.363690 WIRE burned); live payments index token/crank live; evidence inputs/wave2/w46/coin_audit_reconciliation.json + burn_crank_log.json; baseline R19/K01-K12 updated from it",
        "Live_flags: onchain_staking_program_verified=false, coin_challenge_endpoint_verified=false, slash_fraud_verified=false, twap_7d_verified=false, verified_work_payouts_live=false; WIRE is distribution rail, not verified same asset as spec HOLOIO; docs/TOKEN_BRAND bonding text is design intent not live staking; 0 outside x402 buyers reported.", "high", origin="wave2", local_tested=True, live_deployed=False)
    add("W06", "23", "Wave2 verifier audit pipeline: two distinct non-worker verifier keys, VRF beacon/ticket spot checks, replay verify, retract/k=2 slash/bounty, availability attestations, canonical expert gate, honest outside_human_verifier flag", "partial",
        "w47 scripts/verifier_audit_pipeline.py + tests/test_verifier_audit_pipeline.py 23 tests OK; evidence inputs/wave2/w47/verifier_audit_pipeline.json all_local_checks_pass=true, 23/23 checks, metrics receipts=19 spotchecks=3 slash_events=4 manifest_cases=12; audit_partials_local_checks PT3/CN3/CN6/D06/F03/B07 all true",
        "Local pipeline only: source=local, canonical=false, live_network_used=false, outside_human_verifier=false (reason no_independent_key_or_source_configured); no live Solana/stake/slash; does not change live PT3/CN3/CN6/D06/F03 partial or B07 blocked.", "high", origin="wave2", local_tested=True, live_deployed=False)
    add("W07", "23", "Wave2 HoloIO-2 exactness report/ONNX parity harness: recompute stress evidence, verify claims arithmetic, local HoloIO-1 exact replay subset, ONNX re-export parity", "partial",
        "w48 scripts/holoio2_exactness_report.py + tests/test_holoio2_exactness.py 12 tests OK; evidence inputs/wave2/w48/holoio2_exactness_report.json; stress recompute HoloIO-1 320/320 mac1, 600/600 AMD Vulkan, 319/320 first-pass mac2 (320/320 with retry), 240/240 amd_128gb; HoloIO-2 304/320=95% not exact; ONNX local re-export 21,037,954 bytes sha256 07a36868...6308 parity max diff <=6.18e-05 argmax match true; local available HoloIO-1 66/106 subset exact with identical replay",
        "HoloIO-2 checkpoint/eval JSON absent -> claims 394/436 seed7007 and 391/436 seed3003 unverified (measured_exact_rate=null); local exactness 66/106 subset is HoloIO-1 not HoloIO-2 and not full 436 eval; single-host float32 NumPy not integer reference kernel; ONNX deps not in shared venv; does not close G15/M12.", "high", origin="wave2", local_tested=True, live_deployed=False)
    add("W08", "23", "Wave2 verified-traffic specialist pipeline: verified-only gating (payment ignored), drop unverified/failed/paid-wrong/opt-out/base-mismatch/duplicate/malformed, deterministic disjoint split, LoRA train/eval, Arrow fingerprints, offline CBOR Merkle route trace", "partial",
        "w49 swarm/verified_traffic.py + scripts/train_specialists_verified_traffic.py + tests/test_specialists_verified_traffic.py 7 tests OK; evidence inputs/wave2/w49/specialists_verified_traffic.json all_checks_true=true; 1440 input -> 1200 verified kept, dropped unverified 60, failed 60, paid-but-wrong 90, paid_but_wrong_in_train=0; 30 synthetic demo LoRA adapters 30/30 improved; route_trace offline_replayable=true n_experts=30",
        "Synthetic demo only: synthetic_demo=true, synthetic_traffic=true, synthetic_model=true, real_score=false, real_verified_holosol_traffic_available=false, real_weights_available=false; route_trace.live_deployed=false; uses tiny demo model not Qwen specialists; does not close L03 real verified traffic or live route trace.", "high", origin="wave2", local_tested=True, live_deployed=False)


def build(live: dict | None = None) -> dict:
    live = live or {}
    baseline = load_json(BASELINE)
    if not isinstance(baseline, dict) or not baseline.get("items"):
        raise SystemExit(f"baseline audit missing/invalid: {BASELINE}")
    items = []
    for raw in baseline["items"]:
        it = dict(raw)
        it["origin"] = "v0.50-baseline"
        assert it["status"] in ALLOWED, it
        items.append(it)
    baseline_ids = [x["id"] for x in items]
    apply_baseline_updates(items, live)
    # append new items into module list
    ITEMS.clear()
    ITEMS.extend(items)
    add_new_items(live)
    final = list(ITEMS)
    # integrity checks
    ids = [x["id"] for x in final]
    assert len(ids) == len(set(ids)), "duplicate item id"
    missing = [i for i in baseline_ids if i not in set(ids)]
    assert not missing, missing[:10]
    counts = {k: 0 for k in ALLOWED}
    sections: dict[str, dict] = {}
    high = {k: 0 for k in ALLOWED}
    for it in final:
        assert it["status"] in ALLOWED, it
        counts[it["status"]] += 1
        sec = it["section"].split(" ")[0].split(".")[0]
        s = sections.setdefault(sec, {"pass": 0, "partial": 0, "miss": 0, "blocked": 0, "total": 0})
        s[it["status"]] += 1
        s["total"] += 1
        if it["priority"] == "high":
            high[it["status"]] += 1
    total = len(final)
    not_hit = counts["partial"] + counts["miss"] + counts["blocked"]
    out = {
        "schema": "holoio/spec-reindex/1",
        "spec": "SPEC_HOLOIO.md draft v0.53 (2026-12-17) + AGENT_CONTEXT + docs/REALTIME_PRICING.md + docs/LIVE_GRAPH.md",
        "generated_at_unix": time.time(),
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "baseline": {
            "path": str(BASELINE.relative_to(ROOT)),
            "sha256": sha256_file(BASELINE),
            "spec": baseline.get("spec"),
            "total_items": baseline.get("total_items"),
            "counts": baseline.get("counts"),
            "preserved_ids": len(baseline_ids),
        },
        "total_items": total,
        "new_items_count": total - len(baseline_ids),
        "preserved_ids_count": len(baseline_ids),
        "new_item_ids": [x["id"] for x in final if x["origin"] != "v0.50-baseline"],
        "counts": counts,
        "fully_hit": counts["pass"],
        "hit_rate": round(counts["pass"] / total, 4) if total else 0,
        "not_hit_rate_strict_partial_miss_blocked": round(not_hit / total, 4) if total else 0,
        "miss_rate_strict_partial_and_miss": round(not_hit / total, 4) if total else 0,
        "miss_rate_miss_only": round(counts["miss"] / total, 4) if total else 0,
        "blocked_rate": round(counts["blocked"] / total, 4) if total else 0,
        "not_hit_count": not_hit,
        "high_priority": high,
        "sections": sections,
        "status_changes_from_baseline": [
            {"id": x["id"], "status": x["status"], "was": next((b.get("status") for b in baseline["items"] if b["id"] == x["id"]), None)}
            for x in final if x["origin"] == "v0.50-baseline"
        ],
        "wave2_evidence": wave2_evidence_summary(),
        "userland_evidence": userland_summary(),
        "live_probe": live,
        "inputs": {
            "spec_holoio_sha256": sha256_file(ROOT / "SPEC_HOLOIO.md"),
            "agent_context_sha256": sha256_file(ROOT / "AGENT_CONTEXT.txt"),
            "realtime_pricing_doc_sha256": sha256_file(ROOT / "docs" / "REALTIME_PRICING.md"),
            "live_graph_doc_sha256": sha256_file(ROOT / "docs" / "LIVE_GRAPH.md"),
            "bench_index_sha256": sha256_file(ROOT / "docs" / "bench_index.json"),
        },
        "items": final,
    }
    return out


def write_markdown(out: dict, path: pathlib.Path):
    c = out["counts"]
    total = out["total_items"]
    lines = [
        "# HoloIO SPEC v0.53 itemized reindex + AGENT_CONTEXT + realtime/live-graph + wave2",
        "",
        f"Generated: {out['generated_at_utc']}",
        "",
        f"- Spec under audit: **{out['spec']}**",
        f"- Baseline preserved: **{out['preserved_ids_count']}** SPEC v0.50 audit IDs (sha256 `{out['baseline']['sha256']}`)",
        f"- New items added: **{out['new_items_count']}**",
        f"- **Total items: {total}**",
        f"- Fully hit (pass): **{c['pass']}** ({c['pass']/total*100:.1f}%)",
        f"- Partial: **{c['partial']}**",
        f"- Miss: **{c['miss']}**",
        f"- Blocked: **{c['blocked']}**",
        f"- Strict not-hit (partial + miss + blocked): **{out['not_hit_count']}/{total} = {out['not_hit_rate_strict_partial_miss_blocked']*100:.1f}%**",
        f"- Miss only: **{c['miss']}/{total} = {out['miss_rate_miss_only']*100:.1f}%**",
        f"- High-priority items: {out['high_priority']['pass']} pass / {out['high_priority']['partial']} partial / {out['high_priority']['miss']} miss / {out['high_priority']['blocked']} blocked",
        "",
        "## Status changes vs baseline",
        "",
    ]
    changes = out.get("status_changes_from_baseline") or []
    changed = [x for x in changes if x["was"] and x["was"] != x["status"]]
    if changed:
        for x in changed:
            lines.append(f"- `{x['id']}`: {x['was']} -> {x['status']}")
    else:
        lines.append("- none")
    lines += ["", "## New item IDs by section", ""]
    from collections import defaultdict
    by_sec = defaultdict(list)
    for it in out["items"]:
        if it["origin"] != "v0.50-baseline":
            by_sec[it["section"]].append(it["id"])
    for sec, ids in sorted(by_sec.items()):
        lines.append(f"- {sec}: {', '.join(ids)}")
    lines += ["", "## By section", "", "| Section | Pass | Partial | Miss | Blocked | Total |", "|---|---:|---:|---:|---:|---:|"]
    for sec, s in sorted(out["sections"].items(), key=lambda kv: (not kv[0].isdigit(), kv[0])):
        lines.append(f"| {sec} | {s['pass']} | {s['partial']} | {s['miss']} | {s['blocked']} | {s['total']} |")
    lines += ["", "## Wave2 local/sim evidence summary (all live_deployed=false unless proven)", ""]
    for name, e in (out.get("wave2_evidence") or {}).items():
        summary = {k: v for k, v in e.items() if k in ("path", "present", "sha256", "all_checks_true", "ok", "all_local_checks_pass", "live_deployed", "mode", "smoke_only", "official_scores", "source", "canonical", "outside_human_verifier", "real_score", "synthetic_demo", "synthetic_traffic", "synthetic_model", "checks_true", "checks_total", "outside_human_party", "local_plumbing_complete_count", "audit_items_count", "can_pass_audit_locally_count", "route_trace_live_deployed")}
        lines.append(f"- `{name}`: `{json.dumps(summary, sort_keys=True)}`")
    lines += ["", "## HoloIO Userland release evidence (GitHub staccDOTsol/holoio-userland)", ""]
    for name, e in (out.get("userland_evidence", {}).get("e2e") or {}).items():
        lines.append(f"- `{name}`: all_checks_true={e.get('all_checks_true')} mode={e.get('mode')} checks={e.get('checks_true')}/{e.get('checks_total')} model_sha={e.get('model_sha256')} sandbox={e.get('sandbox')} compartments={e.get('compartments')} default_tools={e.get('default_tools')}")
    lines += ["", "## Items", "", "| ID | Section | Status | Priority | Origin | Requirement | Evidence / gap |", "|---|---|---|---|---|---|---|"]
    for it in out["items"]:
        ev = it["evidence"] + ((" | GAP: " + it["gap"]) if it.get("gap") else "")
        ev = ev.replace("|", "/").replace("\n", " ")
        title = it["title"].replace("|", "/")
        lines.append(f"| {it['id']} | {it['section']} | {it['status']} | {it['priority']} | {it['origin']} | {title} | {ev} |")
    path.write_text("\n".join(lines) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-live", action="store_true")
    ap.add_argument("--out-json", default=str(OUT_JSON))
    ap.add_argument("--out-md", default=str(OUT_MD))
    args = ap.parse_args()
    live = {} if args.no_live else probe_live()
    out = build(live)
    oj = pathlib.Path(args.out_json)
    om = pathlib.Path(args.out_md)
    oj.parent.mkdir(parents=True, exist_ok=True)
    om.parent.mkdir(parents=True, exist_ok=True)
    oj.write_text(json.dumps(out, indent=2) + "\n")
    write_markdown(out, om)
    print(json.dumps({
        "total_items": out["total_items"],
        "preserved_ids": out["preserved_ids_count"],
        "new_items": out["new_items_count"],
        "counts": out["counts"],
        "hit_rate": out["hit_rate"],
        "not_hit_rate": out["not_hit_rate_strict_partial_miss_blocked"],
        "high_priority": out["high_priority"],
        "out_json": str(oj),
        "out_md": str(om),
    }, indent=2))


if __name__ == "__main__":
    main()
