#!/usr/bin/env python3
"""FTL Intercomposer simulate-as-verify simulation + measurement (REBUILD v0.2 step 4).

Produces ``results/ftl_verify_sim.json`` with:
  * deterministic mock DEX/AMM domain (2 dummy pools, named-slot state),
  * pass/fail matrix: positive single-hop and multi-hop routes -> verify pass
    (score 1.0, trust 0.5 from a different bonded verifier key); negative
    cases (bad route, expired deadline, insufficient output, wrong slot,
    nonce replay, state-diff mismatch, output mismatch) -> verify fail
    (score 0.0, trust 0.0),
  * ``qwg/cairn/1`` verify cairns with score + eval-set hash; old vouch/tip
    ignored; self-verify/unbonded/legacy-stake ignored; fresh bond cairn only;
    wrong verify retracted and slashed,
  * verification latency (single-tx simulation, 8-case eval payload, end-to-end
    verify cairn through PoW + paid relay + f_read),
  * honest boundary: single-tx simulation on 2 dummy pools, not 37-DEX
    production FTL, paper results not reproduced.

Run:  /Users/stacc/holoio/.venv/bin/python scripts/ftl_verify_sim.py
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import statistics
import sys
import time
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from swarm import ftl_verify as ftl  # noqa: E402
from swarm import graph_bus as g  # noqa: E402

RESULTS_PATH = ROOT / "results" / "ftl_verify_sim.json"
GRAPH_BUS_PATH = ROOT / "swarm" / "graph_bus.py"

CLOCK_START = 1_700_000_000.0


def _stats(values_us: list[float]) -> dict:
    ordered = sorted(values_us)
    n = len(ordered)
    p95 = ordered[min(n - 1, int(round(0.95 * (n - 1))))]
    return {
        "n": n,
        "mean_us": round(statistics.fmean(ordered), 3),
        "p50_us": round(statistics.median(ordered), 3),
        "p95_us": round(p95, 3),
        "min_us": round(ordered[0], 3),
        "max_us": round(ordered[-1], 3),
    }


def _clock() -> g.FakeClock:
    return g.FakeClock(CLOCK_START)


def _sim_keys(names: list[str]) -> dict[str, g.KeyPair]:
    return {name: g.key_from_seed(f"w22sim/{name}", name) for name in names}


def _fresh_two_key_bus(worker: g.KeyPair, verifier: g.KeyPair):
    bus = g.GraphBus(
        registry={worker.pubkey_hex, verifier.pubkey_hex}, clock=_clock()
    )
    relay = ftl.make_paid_relay(bus.graph)
    bond_posts = ftl.register_and_bond_all(bus, relay, [worker, verifier])
    return bus, relay, bond_posts


def _write_out(obj: Any) -> None:
    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULTS_PATH.write_text(json.dumps(obj, indent=1, sort_keys=True) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# 1. Domain + eval set
# ---------------------------------------------------------------------------


def build_domain_section(dom: ftl.FTLDomain, es: dict) -> tuple[dict, dict]:
    es_hash = ftl.eval_set_hash(es)
    domain_doc = {
        "name": ftl.DOMAIN,
        "mock": True,
        "amm": "constant_product_int_with_fee",
        "fee_denom": ftl.FEE_DENOM,
        "max_reserve_drift_bps": ftl.MAX_RESERVE_DRIFT_BPS,
        "slot_state_rule": "sha256(seed|drift|pool_id|slot) -> deterministic +-5% drift around base reserves",
        "used_nonces_rule": "sha256(seed|nonce|slot|i) % 1e6 for i in range(4): deterministic replay guard per slot",
        "used_nonces_per_slot": ftl.USED_NONCES_PER_SLOT,
        "pools": [p.to_dict() for p in dom.pools],
        "routes": {
            "single_hop": {"pool": "pool_a", "token_in": "AAA", "token_out": "BBB"},
            "multi_hop": [
                {"pool": "pool_a", "token_in": "AAA", "token_out": "BBB"},
                {"pool": "pool_b", "token_in": "BBB", "token_out": "CCC"},
            ],
        },
        "tx_schema": ftl.TX_SCHEMA,
        "result_payload_schema": ftl.RESULT_PAYLOAD_SCHEMA,
        "verify_payload_schema": ftl.VERIFY_PAYLOAD_SCHEMA,
        "checks_run_by_simulation": [
            "schema", "named_slot_match", "deadline", "nonce_replay",
            "route_legality_token_chain", "slippage_min_out",
            "claimed_output", "state_diff_reserves_after", "constant_product_invariant",
        ],
        "cairn_bus": {
            "module": "swarm/graph_bus.py (verbatim copy of w25 graph_bus.py)",
            "graph_bus_sha256": hashlib.sha256(GRAPH_BUS_PATH.read_bytes()).hexdigest(),
            "verify_evidence": "only fresh qwg/cairn/1 verify cairns with score + eval-set hash, bonded swarm verifier != worker",
            "trust": "EMA alpha=0.5 over accepted verify scores; old vouch/tip/social never read",
        },
    }
    eval_section = {
        "doc": es,
        "hash": es_hash,
        "hash_len": len(es_hash),
        "slots": es["slots"],
        "name": es["name"],
    }
    return domain_doc, eval_section


# ---------------------------------------------------------------------------
# 2. Matrix: positive + negative cases through the full cairn flow
# ---------------------------------------------------------------------------


def _case_specs(dom: ftl.FTLDomain, es: dict) -> list[dict]:
    pos_single = dom.build_result_payload(es, hops=[ftl.ROUTE_SINGLE_HOP])
    pos_multi = dom.build_result_payload(es, hops=ftl.ROUTE_MULTI_HOP)
    specs = [
        {"case": "positive_single_hop", "kind": "positive", "expected_pass": True,
         "expected_reason": None, "payload": pos_single},
        {"case": "positive_multi_hop", "kind": "positive", "expected_pass": True,
         "expected_reason": None, "payload": pos_multi},
    ]
    for mut in ftl.MUTATIONS:
        specs.append(
            {
                "case": f"negative_{mut}",
                "kind": "negative",
                "expected_pass": False,
                "expected_reason": mut,
                "payload": ftl.mutate_result_payload(dom, pos_single, 0, mut),
            }
        )
    return specs


def run_matrix(dom: ftl.FTLDomain, es: dict, esh: str, slot: int) -> dict:
    worker, verifier = _sim_keys(["worker", "verifier"]).values()
    assert worker.pubkey_hex != verifier.pubkey_hex
    rows: list[dict] = []
    trail_positive: dict = {}
    all_verify_cairn_ok = True
    all_verifier_ne_worker = True
    all_queued_invisible = True

    for spec in _case_specs(dom, es):
        name = spec["case"]
        bus, relay, bond_posts = _fresh_two_key_bus(worker, verifier)
        task = ftl.make_task_hash(name, esh, slot)
        flow = ftl.post_result_flow(
            bus, worker, task, spec["payload"], esh, slot,
            value=1.0, case_name=name,
        )
        bus.pump(relay)
        fv_before = bus.f_read()

        ep = ftl.FTLVerifyEndpoint(bus, dom, verifier, es)
        t0 = time.perf_counter()
        out = ep.verify_result_post(flow["result_post"])
        t_endpoint_ms = (time.perf_counter() - t0) * 1000.0
        queued_evidence = len(bus.f_read()["verify_evidence"])

        t0 = time.perf_counter()
        bus.pump(relay)
        t_relay_ms = (time.perf_counter() - t0) * 1000.0
        t0 = time.perf_counter()
        fv_after = bus.f_read()
        t_fread_ms = (time.perf_counter() - t0) * 1000.0

        cairn = ftl.validate_verify_cairn(out["verify_post"])
        cairn_ok = (
            cairn["schema"] == "qwg/cairn/1"
            and cairn["kind"] == "verify"
            and set(cairn["score"]) == {"value", "eval_set"}
            and cairn["score"]["eval_set"] == esh
            and cairn["score"]["value"] in (0.0, 1.0)
            and cairn["prev"] == flow["result_hash"]
            and cairn["task"] == task
        )
        all_verify_cairn_ok &= cairn_ok
        verifier_ne_worker = (
            out["verifier"] != worker.pubkey_hex
            and fv_after["verify_evidence"][0]["verifier"] != fv_after["verify_evidence"][0]["worker"]
        ) if fv_after["verify_evidence"] else False
        all_verifier_ne_worker &= verifier_ne_worker
        all_queued_invisible &= queued_evidence == 0
        verdict = out["verdict"]
        row = {
            "case": name,
            "kind": spec["kind"],
            "expected_pass": spec["expected_pass"],
            "expected_reason": spec["expected_reason"],
            "verified_pass": bool(verdict["pass"]),
            "verdict_reason": verdict["reason"],
            "verdict_detail": verdict["detail"],
            "score": out["score"],
            "fraction": verdict["fraction"],
            "cases_passed": verdict["cases_passed"],
            "cases_total": verdict["cases_total"],
            "failed_cases": verdict["failed_cases"],
            "cairn_valid": cairn_ok,
            "verify_cairn_schema": cairn["schema"],
            "verify_cairn_kind": cairn["kind"],
            "verify_cairn_score": cairn["score"],
            "result_hash": flow["result_hash"],
            "verify_cairn_hash": out["verify_hash"],
            "worker": worker.pubkey_hex,
            "verifier": out["verifier"],
            "verifier_ne_worker": verifier_ne_worker,
            "trust_before": ftl.trust_of(fv_before, worker.pubkey_hex),
            "trust_after": ftl.trust_of(fv_after, worker.pubkey_hex),
            "verify_evidence_n": len(fv_after["verify_evidence"]),
            "queued_visible_before_relay": queued_evidence,
            "latency_ms": {
                "verify_endpoint": round(t_endpoint_ms, 4),
                "simulation_only_us": round(verdict["simulation_time_us"], 3),
                "relay_drain_and_ingest": round(t_relay_ms, 4),
                "f_read": round(t_fread_ms, 4),
            },
            "match": (
                bool(verdict["pass"]) == spec["expected_pass"]
                and verdict["reason"] == spec["expected_reason"]
            ),
        }
        rows.append(row)

        if name == "positive_single_hop":
            trail_positive = {
                "task": task,
                "bond_worker": g.cairn_hash_of_post(bond_posts[0]),
                "bond_verifier": g.cairn_hash_of_post(bond_posts[1]),
                "claim": flow["claim_hash"],
                "result": flow["result_hash"],
                "verify": out["verify_hash"],
                "result_payload_body": flow["body"],
                "verify_payload_body": out["verify_body"],
                "verify_cairn": cairn,
                "verify_payload_summary": {
                    "schema": out["verify_payload"]["schema"],
                    "task": out["verify_payload"]["task"],
                    "result": out["verify_payload"]["result"],
                    "eval_set": out["verify_payload"]["eval_set"],
                    "value": out["verify_payload"]["value"],
                    "pass": out["verify_payload"]["pass"],
                    "fraction": out["verify_payload"]["fraction"],
                    "cases_passed": out["verify_payload"]["cases_passed"],
                    "cases_total": out["verify_payload"]["cases_total"],
                    "reason": out["verify_payload"]["reason"],
                },
            }

    summary = {
        "total": len(rows),
        "positive_cases": sum(1 for r in rows if r["kind"] == "positive"),
        "negative_cases": sum(1 for r in rows if r["kind"] == "negative"),
        "matched_expected": sum(1 for r in rows if r["match"]),
        "positive_scores": sorted({r["score"] for r in rows if r["kind"] == "positive"}),
        "negative_scores": sorted({r["score"] for r in rows if r["kind"] == "negative"}),
        "positive_trust_after": sorted({r["trust_after"] for r in rows if r["kind"] == "positive"}),
        "negative_trust_after": sorted({r["trust_after"] for r in rows if r["kind"] == "negative"}),
    }
    return {
        "rows": rows,
        "summary": summary,
        "trail_positive": trail_positive,
        "all_verify_cairn_ok": all_verify_cairn_ok,
        "all_verifier_ne_worker": all_verifier_ne_worker,
        "all_queued_invisible": all_queued_invisible,
    }


# ---------------------------------------------------------------------------
# 3. Cairn semantics: old vouch/tip ignored, fresh bond only, self-verify, retract
# ---------------------------------------------------------------------------


def run_vouch_tip_check(dom: ftl.FTLDomain, es: dict, esh: str, slot: int) -> dict:
    worker, verifier = _sim_keys(["worker", "verifier"]).values()
    legacy = g.key_from_seed("w22sim/legacy-old", "legacy")
    bus, relay, _ = _fresh_two_key_bus(worker, verifier)
    pos_payload = dom.build_result_payload(es, hops=[ftl.ROUTE_SINGLE_HOP])

    vouch_text = json.dumps(
        {"kind": "vouch", "vouched": worker.pubkey_hex, "what": "verify",
         "score": {"value": 1.0, "eval_set": esh}},
        separators=(",", ":"),
    )
    tip_text = json.dumps(
        {"kind": "tip", "to": worker.pubkey_hex, "amount": 5000}, separators=(",", ":")
    )
    # Pre-schema legacy vouch + tip inscribed directly onto the graph.
    pre_vouch = bus.graph.seed_legacy(vouch_text, legacy, bits=20, reason="legacy_vouch")
    pre_tip = bus.graph.seed_legacy(tip_text, legacy, bits=20, reason="legacy_tip")
    bus.ingest(pre_vouch)
    bus.ingest(pre_tip)

    task = ftl.make_task_hash("vouch-tip", esh, slot)
    flow = ftl.post_result_flow(bus, worker, task, pos_payload, esh, slot, case_name="vouch-tip")
    bus.pump(relay)

    # Post-schema old-style vouch/tip + wrong-schema verify are still ignored.
    post_schema_hashes = []
    for text in (
        vouch_text,
        tip_text,
        g.canonical_json(
            {"schema": "qwg/cairn/0", "kind": "verify", "task": task, "prev": flow["result_hash"],
             "slot": slot, "body": flow["body"], "score": {"value": 1.0, "eval_set": esh}}
        ).decode("utf-8"),
    ):
        post = g.make_post(text, legacy, bits=20)
        bus.graph._inscribe(post)
        bus.ingest(post)
        post_schema_hashes.append(g.post_hash(post))

    fv_before = bus.f_read()
    old_hashes = {g.post_hash(pre_vouch), g.post_hash(pre_tip), *post_schema_hashes}

    ep = ftl.FTLVerifyEndpoint(bus, dom, verifier, es)
    out = ep.verify_result_post(flow["result_post"])
    bus.pump(relay)
    fv_after = bus.f_read()
    evidence_hashes = {v["verify"] for v in fv_after["verify_evidence"]}

    return {
        "legacy_vouch_hash": g.post_hash(pre_vouch),
        "legacy_tip_hash": g.post_hash(pre_tip),
        "post_schema_old_vouch_tip_hashes": post_schema_hashes,
        "old_hashes": sorted(old_hashes),
        "pre_verify": {
            "verify_evidence_n": len(fv_before["verify_evidence"]),
            "trust": fv_before["trust"],
            "counts": fv_before["counts"],
        },
        "old_posts_in_verify_evidence": sorted(old_hashes & evidence_hashes),
        "old_posts_score_zero": len(old_hashes & evidence_hashes) == 0 and fv_before["verify_evidence"] == [] and fv_before["trust"] == {},
        "control_after_fresh_verify_cairn": {
            "verify_evidence_n": len(fv_after["verify_evidence"]),
            "verify_hashes": sorted(evidence_hashes),
            "fresh_verify_hash": out["verify_hash"],
            "trust": fv_after["trust"],
            "score": out["score"],
            "eval_set": out["eval_set"],
        },
        "only_fresh_cairn_moves_trust": (
            fv_before["verify_evidence"] == []
            and fv_before["trust"] == {}
            and len(fv_after["verify_evidence"]) == 1
            and out["verify_hash"] in evidence_hashes
            and len(old_hashes & evidence_hashes) == 0
            and abs(ftl.trust_of(fv_after, worker.pubkey_hex) - 0.5) < 1e-12
        ),
        "counts_after": fv_after["counts"],
    }


def run_fresh_bond_check(dom: ftl.FTLDomain, es: dict, esh: str, slot: int) -> dict:
    clock = _clock()
    worker = g.key_from_seed("w22sim/worker", "worker")
    legacy_v = g.key_from_seed("w22sim/legacy-verifier", "legacy_verifier")
    fresh_v = g.key_from_seed("w22sim/fresh-verifier", "fresh_verifier")
    registry = {worker.pubkey_hex, legacy_v.pubkey_hex, fresh_v.pubkey_hex}
    bus = g.GraphBus(registry=registry, clock=clock)
    relay = ftl.make_paid_relay(bus.graph)
    ftl.register_and_bond_all(bus, relay, [worker])
    pos_payload = dom.build_result_payload(es, hops=[ftl.ROUTE_SINGLE_HOP])
    task = ftl.make_task_hash("fresh-bond", esh, slot)
    flow = ftl.post_result_flow(bus, worker, task, pos_payload, esh, slot, case_name="fresh-bond")
    bus.pump(relay)

    # Legacy stake is NOT a bond.
    bus.ledger.credit_legacy_stake(legacy_v.pubkey_hex, 1000)
    legacy_class_before = bus.class_of(legacy_v.pubkey_hex)
    legacy_bonded_before = bus.ledger.bonded(legacy_v.pubkey_hex)
    bus.post_verify(legacy_v, task, flow["result_hash"], esh, 1.0, slot)
    bus.pump(relay)
    fv_legacy = bus.f_read()
    legacy_ignored_reasons = [i["reason"] for i in fv_legacy["ignored_cairns"]]

    # Registered but unbonded key is rejected too.
    fresh_class_before = bus.class_of(fresh_v.pubkey_hex)
    bus.post_verify(fresh_v, task, flow["result_hash"], esh, 1.0, slot)
    bus.pump(relay)
    fv_unbonded = bus.f_read()

    # Fresh bond cairn makes the verifier swarm; then verify is accepted.
    bond_post = bus.post_bond(fresh_v, 100, slot=0)
    bond_hash = g.cairn_hash_of_post(bond_post)
    bus.pump(relay)
    fresh_class_after = bus.class_of(fresh_v.pubkey_hex)
    fresh_bonded_after = bus.ledger.bonded(fresh_v.pubkey_hex)
    ep = ftl.FTLVerifyEndpoint(bus, dom, fresh_v, es)
    out = ep.verify_result_post(flow["result_post"])
    bus.pump(relay)
    fv_after = bus.f_read()

    return {
        "legacy_stake": {
            "credited": 1000,
            "class": legacy_class_before,
            "bonded": legacy_bonded_before,
            "bond_records": bus.ledger.bond_records(legacy_v.pubkey_hex),
            "verify_attempt_ignored_reasons": legacy_ignored_reasons,
            "trust_after_attempt": ftl.trust_of(fv_legacy, worker.pubkey_hex),
            "not_a_bond": legacy_bonded_before == 0 and legacy_class_before == "staked_anonymous"
            and "verifier_not_staked" in legacy_ignored_reasons,
        },
        "unbonded_registered_verifier": {
            "class": fresh_class_before,
            "verify_attempt_evidence_n": len(fv_unbonded["verify_evidence"]),
            "ignored": "verifier_not_staked" in [i["reason"] for i in fv_unbonded["ignored_cairns"]],
            "trust_after_attempt": ftl.trust_of(fv_unbonded, worker.pubkey_hex),
        },
        "fresh_bond_cairn": {
            "bond_cairn_hash": bond_hash,
            "bond_cairn_schema": "qwg/cairn/1",
            "recorded_in_ledger": bus.ledger.bond_cairns.get(bond_hash) == fresh_v.pubkey_hex,
            "class_after": fresh_class_after,
            "bonded_after": fresh_bonded_after,
            "verify_evidence_n": len(fv_after["verify_evidence"]),
            "verify_hash": out["verify_hash"],
            "score": out["score"],
            "trust_after": ftl.trust_of(fv_after, worker.pubkey_hex),
            "enabled_verify": (
                fresh_class_after == "swarm" and fresh_bonded_after == 100
                and len(fv_after["verify_evidence"]) == 1
                and abs(ftl.trust_of(fv_after, worker.pubkey_hex) - 0.5) < 1e-12
            ),
        },
    }


def run_self_verify_check(dom: ftl.FTLDomain, es: dict, esh: str, slot: int) -> dict:
    worker, verifier = _sim_keys(["worker", "verifier"]).values()
    bus, relay, _ = _fresh_two_key_bus(worker, verifier)
    pos_payload = dom.build_result_payload(es, hops=[ftl.ROUTE_SINGLE_HOP])
    task = ftl.make_task_hash("self-verify", esh, slot)
    flow = ftl.post_result_flow(bus, worker, task, pos_payload, esh, slot, case_name="self-verify")
    bus.pump(relay)
    self_post = bus.post_verify(worker, task, flow["result_hash"], esh, 1.0, slot)
    bus.pump(relay)
    fv = bus.f_read()
    return {
        "self_verify_hash": g.cairn_hash_of_post(self_post),
        "ignored_reasons": [i["reason"] for i in fv["ignored_cairns"]],
        "self_verify_ignored": "self_verify" in [i["reason"] for i in fv["ignored_cairns"]],
        "verify_evidence_n": len(fv["verify_evidence"]),
        "trust_after": ftl.trust_of(fv, worker.pubkey_hex),
    }


def run_wrong_eval_set_check(dom: ftl.FTLDomain, es: dict, esh: str, slot: int) -> dict:
    worker, verifier = _sim_keys(["worker", "verifier"]).values()
    bus, relay, _ = _fresh_two_key_bus(worker, verifier)
    pos_payload = dom.build_result_payload(es, hops=[ftl.ROUTE_SINGLE_HOP])
    task = ftl.make_task_hash("wrong-eval-set", esh, slot)
    flow = ftl.post_result_flow(bus, worker, task, pos_payload, esh, slot, case_name="wrong-eval-set")
    bus.pump(relay)
    other_es = ftl.build_eval_set(name="other-eval-set", slots=es["slots"])
    other_hash = ftl.eval_set_hash(other_es)
    bus.post_verify(verifier, task, flow["result_hash"], other_hash, 1.0, slot)
    bus.pump(relay)
    fv = bus.f_read()
    reasons = [i["reason"] for i in fv["ignored_cairns"]]
    return {
        "other_eval_set_hash": other_hash,
        "differs_from_eval_set": other_hash != esh,
        "ignored_reasons": reasons,
        "wrong_eval_set_ignored": "verify_eval_set_mismatch" in reasons,
        "verify_evidence_n": len(fv["verify_evidence"]),
        "trust_after": ftl.trust_of(fv, worker.pubkey_hex),
    }


def run_retract_slash_check(dom: ftl.FTLDomain, es: dict, esh: str, slot: int) -> dict:
    keys = _sim_keys(["worker", "bad", "sup1", "sup2"])
    worker, bad, sup1, sup2 = (keys[n] for n in ("worker", "bad", "sup1", "sup2"))
    bus = g.GraphBus(
        registry={k.pubkey_hex for k in keys.values()}, clock=_clock()
    )
    relay = ftl.make_paid_relay(bus.graph)
    ftl.register_and_bond_all(bus, relay, list(keys.values()), amount=100)
    base = dom.build_result_payload(es, hops=[ftl.ROUTE_SINGLE_HOP])
    bad_payload = ftl.mutate_result_payload(dom, base, 0, "insufficient_output")
    task = ftl.make_task_hash("retract-slash", esh, slot)
    flow = ftl.post_result_flow(bus, worker, task, bad_payload, esh, slot, case_name="retract")
    bus.pump(relay)

    # Lying verifier: posts verify score 1.0 for a result that fails simulation.
    bad_verify = bus.post_verify(bad, task, flow["result_hash"], esh, 1.0, slot)
    bad_verify_hash = g.cairn_hash_of_post(bad_verify)
    bus.pump(relay)
    fv_after_bad_verify = bus.f_read()

    r1 = bus.post_retract(
        sup1, task, bad_verify_hash, bad_verify_hash, 0.0, esh, slot,
        reason="simulation fails: insufficient_output",
    )
    bus.pump(relay)
    r1_hash = g.cairn_hash_of_post(r1)
    fv_after_r1 = bus.f_read()
    bus.post_retract(
        sup2, task, r1_hash, bad_verify_hash, 0.0, esh, slot,
        reason="simulation fails: insufficient_output",
    )
    bus.pump(relay)
    fv_final = bus.f_read()

    return {
        "bad_verify_hash": bad_verify_hash,
        "trust_after_bad_verify": ftl.trust_of(fv_after_bad_verify, worker.pubkey_hex),
        "evidence_after_bad_verify": len(fv_after_bad_verify["verify_evidence"]),
        "supporters_after_first_retract": fv_after_r1["retracts"][bad_verify_hash]["supporters"],
        "upheld_after_first_retract": fv_after_r1["retracts"][bad_verify_hash]["upheld"],
        "upheld_final": bad_verify_hash in fv_final["upheld_retracts"],
        "supporters_final": fv_final["retracts"][bad_verify_hash]["supporters"],
        "bad_verifier_bond_before": 100,
        "bad_verifier_bond_after": bus.ledger.bonded(bad.pubkey_hex),
        "bad_verifier_slashed": bus.ledger.slashed(bad.pubkey_hex),
        "verify_evidence_final_n": len(fv_final["verify_evidence"]),
        "trust_final": ftl.trust_of(fv_final, worker.pubkey_hex),
        "wrong_verify_retract_slashed": (
            len(fv_after_bad_verify["verify_evidence"]) == 1
            and bad_verify_hash in fv_final["upheld_retracts"]
            and bus.ledger.bonded(bad.pubkey_hex) == 0
            and bus.ledger.slashed(bad.pubkey_hex) == 100
            and fv_final["verify_evidence"] == []
            and ftl.trust_of(fv_final, worker.pubkey_hex) == 0.0
        ),
    }


# ---------------------------------------------------------------------------
# 4. Latency measurement
# ---------------------------------------------------------------------------


def run_latency(dom: ftl.FTLDomain, es: dict, esh: str, slot: int, pos_payload: dict) -> dict:
    worker, verifier = _sim_keys(["worker", "verifier"]).values()
    max_slot = max(es["slots"])

    # (a) single-tx simulation latency
    sim_times: list[float] = []
    for case in pos_payload["cases"]:
        tx, s = case["tx"], case["slot"]
        for _ in range(50):
            t0 = time.perf_counter()
            res = dom.simulate(tx, s)
            sim_times.append((time.perf_counter() - t0) * 1e6)
            assert res["pass"]

    # (b) 8-case result payload verification latency
    payload_times: list[float] = []
    for _ in range(100):
        t0 = time.perf_counter()
        v = dom.verify_result_payload(pos_payload, es, result_slot=max_slot)
        payload_times.append((time.perf_counter() - t0) * 1e6)
        assert v["pass"]

    # (c) isolated 8-bit PoW mining (swarm class) for one post
    pow_times: list[float] = []
    kp = g.key_from_seed("w22sim/pow-probe", "pow_probe")
    for i in range(100):
        t0 = time.perf_counter()
        g.make_post(json.dumps({"probe": i}, separators=(",", ":")), kp, 8)
        pow_times.append((time.perf_counter() - t0) * 1e6)

    # (d) end-to-end verify cairn: result already inscribed -> /verify output
    # queued -> paid relay drains -> f_read shows trust. Fresh bus per trial.
    endpoint_ms: list[float] = []
    e2e_ms: list[float] = []
    relay_ms: list[float] = []
    fread_ms: list[float] = []
    sim_us_e2e: list[float] = []
    trials = 20
    for i in range(trials):
        bus, relay, _ = _fresh_two_key_bus(worker, verifier)
        task = ftl.make_task_hash(f"latency-{i}", esh, slot)
        flow = ftl.post_result_flow(
            bus, worker, task, pos_payload, esh, slot, case_name=f"latency-{i}"
        )
        bus.pump(relay)
        ep = ftl.FTLVerifyEndpoint(bus, dom, verifier, es)
        t0 = time.perf_counter()
        out = ep.verify_result_post(flow["result_post"])
        endpoint_ms.append((time.perf_counter() - t0) * 1000.0)
        sim_us_e2e.append(out["verdict"]["simulation_time_us"])
        t1 = time.perf_counter()
        out["verify_post"]  # queued already; relay below
        bus.pump(relay)
        relay_ms.append((time.perf_counter() - t1) * 1000.0)
        t2 = time.perf_counter()
        fv = bus.f_read()
        fread_ms.append((time.perf_counter() - t2) * 1000.0)
        e2e_ms.append((time.perf_counter() - t0) * 1000.0)
        assert out["score"] == 1.0 and abs(ftl.trust_of(fv, worker.pubkey_hex) - 0.5) < 1e-12

    def ms_stats(vals: list[float]) -> dict:
        s = _stats([v * 1000.0 for v in vals])
        return {
            "n": s["n"],
            "mean_ms": round(s["mean_us"] / 1000.0, 4),
            "p50_ms": round(s["p50_us"] / 1000.0, 4),
            "p95_ms": round(s["p95_us"] / 1000.0, 4),
            "max_ms": round(s["max_us"] / 1000.0, 4),
        }

    return {
        "note": "local Python mock measurements on one machine; not production /verify endpoint latency",
        "simulate_single_tx_us": _stats(sim_times),
        "verify_result_payload_8cases_us": _stats(payload_times),
        "pow_8bit_post_mine_us": _stats(pow_times),
        "e2e_verify_cairn": {
            "trials": trials,
            "verify_endpoint_emit_ms": ms_stats(endpoint_ms),
            "paid_relay_drain_ingest_ms": ms_stats(relay_ms),
            "f_read_ms": ms_stats(fread_ms),
            "verify_to_trust_visible_total_ms": ms_stats(e2e_ms),
            "simulation_inside_endpoint_us": _stats(sim_us_e2e),
        },
    }


# ---------------------------------------------------------------------------
# 5. Honest boundary
# ---------------------------------------------------------------------------


def honest_boundary() -> dict:
    return {
        "scope": "single-tx simulation against deterministic slot state on 2 dummy constant-product AMM pools",
        "modelled": [
            "2 dummy AMM pools (pool_a AAA/BBB, pool_b BBB/CCC), 30 bps fee, integer constant-product math",
            "deterministic DEX state at named slots: reserves + used nonces are pure functions of (seed, pool, slot)",
            "single tx building + simulation at the named slot: reserves, slippage/min_out, deadline, nonce/replay, state diffs, invariant",
            "qwg/cairn/1 result -> verify cairn with score + eval-set hash from a different bonded verifier key",
        ],
        "not_proven": [
            "single-tx simulation only: one deterministic tx per named slot; no block building, tx ordering, MEV, or cross-program CPIs",
            "2 dummy pools only: not FTL Intercomposer's 37 DEXes; no real route calldata/ABI decoding or real DEX pool programs",
            "no live Solana RPC, no real finalized slot state, no real DEX reserves; slot state is a pure hash function of (seed, pool, slot)",
            "paper results are not reproduced (SPEC section 9: none reproduced here)",
            "latency numbers are local Python mock measurements, not production /verify endpoint latency",
            "deterministic pass/fail holds for this mock; production simulate-as-verify beyond single txs is unmeasured (REBUILD v0.2 Not proven)",
        ],
        "paper_results_reproduced": False,
        "single_tx_simulation_only": True,
        "dexes_modelled": 2,
        "dexes_in_production_ftl": 37,
        "live_network": False,
        "wallet_spends": 0,
    }


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main() -> int:
    started = time.perf_counter()
    dom = ftl.FTLDomain()
    es = ftl.default_eval_set()
    esh = ftl.eval_set_hash(es)
    slot = max(es["slots"])

    domain_doc, eval_section = build_domain_section(dom, es)
    matrix_out = run_matrix(dom, es, esh, slot)
    vouch = run_vouch_tip_check(dom, es, esh, slot)
    fresh_bond = run_fresh_bond_check(dom, es, esh, slot)
    self_verify = run_self_verify_check(dom, es, esh, slot)
    wrong_eval = run_wrong_eval_set_check(dom, es, esh, slot)
    retract = run_retract_slash_check(dom, es, esh, slot)
    latency = run_latency(dom, es, esh, slot, dom.build_result_payload(es))
    boundary = honest_boundary()

    # Determinism: rerun positive case on a fresh bus/domain and compare verdict
    # + verify cairn JSON (timing fields stripped).
    dom2 = ftl.FTLDomain()
    replay = run_matrix(dom2, es, esh, slot)
    row_a = next(r for r in matrix_out["rows"] if r["case"] == "positive_single_hop")
    row_b = next(r for r in replay["rows"] if r["case"] == "positive_single_hop")
    determinism = {
        "positive_cairn_hash_a": row_a["verify_cairn_hash"],
        "positive_cairn_hash_b": row_b["verify_cairn_hash"],
        "same_verify_cairn_hash": row_a["verify_cairn_hash"] == row_b["verify_cairn_hash"],
        "same_score": row_a["score"] == row_b["score"],
        "same_trust_after": row_a["trust_after"] == row_b["trust_after"],
        "same_slot_state": dom.state_at(slot) == dom2.state_at(slot),
        "eval_set_hash": esh,
    }

    by_case = {r["case"]: r for r in matrix_out["rows"]}
    checks: list[dict] = []

    def check(name: str, cond: bool, detail: str = "") -> None:
        checks.append({"name": name, "pass": bool(cond), "detail": detail})

    check("two_dummy_pools", len(dom.pools) == 2 and set(dom.pools_by_id) == {"pool_a", "pool_b"},
          "pool_a AAA/BBB, pool_b BBB/CCC")
    # AMM math sanity: fee strictly reduces output; invariant non-decreasing.
    out_fee = ftl.swap_output(10_000, 1_000_000, 2_000_000, 30)
    out_nofee = ftl.swap_output(10_000, 1_000_000, 2_000_000, 0)
    o, ni, no = ftl.apply_swap(1_000_000, 2_000_000, 10_000, 30)
    check("amm_math_constant_product_and_fee",
          out_fee < out_nofee and out_fee > 0 and ni * no >= 1_000_000 * 2_000_000,
          f"fee_out={out_fee} nofee_out={out_nofee}")
    check("slot_state_deterministic",
          dom.state_at(slot) == ftl.FTLDomain().state_at(slot)
          and dom.state_at(es["slots"][0]) != dom.state_at(es["slots"][1])
          and dom.used_nonces_at(slot) == ftl.FTLDomain().used_nonces_at(slot),
          "same slot equal across instances; different slots differ")
    check("eval_set_hash_64hex", g.is_hex64(esh) and len(esh) == 64, esh)

    check("positive_single_hop_pass",
          by_case["positive_single_hop"]["verified_pass"] is True
          and by_case["positive_single_hop"]["score"] == 1.0
          and by_case["positive_single_hop"]["fraction"] == 1.0,
          "score 1.0, 8/8 cases")
    check("positive_multi_hop_pass",
          by_case["positive_multi_hop"]["verified_pass"] is True
          and by_case["positive_multi_hop"]["score"] == 1.0
          and by_case["positive_multi_hop"]["fraction"] == 1.0,
          "2-hop AAA->BBB->CCC, score 1.0")
    for mut in ftl.MUTATIONS:
        r = by_case[f"negative_{mut}"]
        check(
            f"negative_{mut}_fail",
            r["verified_pass"] is False and r["score"] == 0.0 and r["verdict_reason"] == mut,
            f"score {r['score']}, fraction {r['fraction']}, reason {r['verdict_reason']}",
        )
    check("matrix_all_match_expected",
          matrix_out["summary"]["matched_expected"] == matrix_out["summary"]["total"]
          and matrix_out["summary"]["total"] == 2 + len(ftl.MUTATIONS),
          f"{matrix_out['summary']['matched_expected']}/{matrix_out['summary']['total']} matched")
    check("verify_cairn_qwg_cairn_1_with_score_and_eval_set",
          matrix_out["all_verify_cairn_ok"],
          "every verify cairn: schema qwg/cairn/1, kind verify, score{value,eval_set=esh}, prev=result")
    check("verifier_key_differs_from_worker",
          matrix_out["all_verifier_ne_worker"],
          "verifier pubkey != worker pubkey in every verified case")
    check("queued_verify_invisible_before_paid_relay",
          matrix_out["all_queued_invisible"],
          "f_read verify_evidence=0 until relay drains queue")
    check("positive_verify_moves_trust",
          all(r["trust_before"] == 0.0 and abs(r["trust_after"] - 0.5) < 1e-12
              for r in matrix_out["rows"] if r["kind"] == "positive"),
          "trust 0.0 -> 0.5 (alpha=0.5, score 1.0)")
    check("negative_verify_score_zero_trust_zero",
          all(r["trust_after"] == 0.0 and r["score"] == 0.0
              for r in matrix_out["rows"] if r["kind"] == "negative"),
          "failed verify: score 0.0, trust 0.0")
    check("old_vouch_tip_ignored",
          vouch["old_posts_score_zero"] is True
          and len(vouch["old_posts_in_verify_evidence"]) == 0
          and vouch["pre_verify"]["counts"]["legacy_ignored"] >= 2,
          f"legacy_ignored={vouch['pre_verify']['counts']['legacy_ignored']}, non_cairn_ignored={vouch['pre_verify']['counts']['non_cairn_ignored']}")
    check("only_fresh_cairn_moves_trust",
          vouch["only_fresh_cairn_moves_trust"] is True,
          "control fresh qwg/cairn/1 verify cairn -> trust 0.5")
    check("self_verify_ignored",
          self_verify["self_verify_ignored"] is True
          and self_verify["verify_evidence_n"] == 0
          and self_verify["trust_after"] == 0.0,
          "worker verify on own result rejected: self_verify")
    check("legacy_stake_not_bond",
          fresh_bond["legacy_stake"]["not_a_bond"] is True
          and "verifier_not_staked" in fresh_bond["legacy_stake"]["verify_attempt_ignored_reasons"],
          "credit_legacy_stake -> staked_anonymous, bonded 0, verify ignored")
    check("unbonded_verifier_ignored",
          fresh_bond["unbonded_registered_verifier"]["verify_attempt_evidence_n"] == 0
          and fresh_bond["unbonded_registered_verifier"]["trust_after_attempt"] == 0.0,
          "registered but no fresh bond -> verify ignored")
    check("fresh_bond_cairn_enables_verifier",
          fresh_bond["fresh_bond_cairn"]["enabled_verify"] is True
          and fresh_bond["fresh_bond_cairn"]["recorded_in_ledger"] is True,
          "fresh bond cairn -> swarm -> verify accepted, trust 0.5")
    check("wrong_eval_set_verify_ignored",
          wrong_eval["wrong_eval_set_ignored"] is True and wrong_eval["trust_after"] == 0.0,
          "verify with different eval_set hash rejected")
    check("wrong_verify_retract_slashed",
          retract["wrong_verify_retract_slashed"] is True,
          "lying verify 1.0 on failing result: k=2 retract -> upheld, bond slashed 100, evidence rolled back, trust 0")
    latency_ok = (
        latency["simulate_single_tx_us"]["mean_us"] > 0
        and latency["verify_result_payload_8cases_us"]["mean_us"] > 0
        and latency["e2e_verify_cairn"]["verify_to_trust_visible_total_ms"]["mean_ms"] > 0
        and latency["e2e_verify_cairn"]["trials"] == 20
    )
    check("verification_latency_measured", latency_ok,
          f"single tx {latency['simulate_single_tx_us']['mean_us']} us; "
          f"8-case verify {latency['verify_result_payload_8cases_us']['mean_us']} us; "
          f"e2e verify->trust {latency['e2e_verify_cairn']['verify_to_trust_visible_total_ms']['mean_ms']} ms")
    check("deterministic_replay", determinism["same_verify_cairn_hash"]
          and determinism["same_score"] and determinism["same_trust_after"]
          and determinism["same_slot_state"],
          "fresh domain + bus gives identical verdict, trust and verify cairn hash")
    check("honest_boundary_declared",
          boundary["paper_results_reproduced"] is False
          and boundary["single_tx_simulation_only"] is True
          and boundary["dexes_modelled"] == 2
          and len(boundary["not_proven"]) >= 5,
          "single-tx simulation on 2 dummy pools; 37-DEX production FTL and paper results not claimed")

    all_checks = all(c["pass"] for c in checks)
    elapsed = time.perf_counter() - started
    out_doc = {
        "schema": "holo/ftl-verify-sim/1",
        "worker": "w22_ftl_verify",
        "rebuild_step": 4,
        "spec": "SPEC v0.7 + REBUILD v0.2 step 4 (FTL Intercomposer simulate-as-verify)",
        "domain": domain_doc,
        "eval_set": eval_section,
        "matrix": matrix_out["rows"],
        "matrix_summary": matrix_out["summary"],
        "cairn_trail": {
            "positive_case": matrix_out["trail_positive"],
            "relay": {
                "paid_relay_env": {"QWG_RELAY": "1", "QWG_RELAY_PAY": "1"},
                "queued_verify_invisible_before_relay": matrix_out["all_queued_invisible"],
            },
        },
        "vouch_tip_ignored": vouch,
        "cairn_semantics": {
            "fresh_bond_and_legacy_stake": fresh_bond,
            "self_verify": self_verify,
            "wrong_eval_set": wrong_eval,
            "wrong_verify_retract_slashed": retract,
        },
        "latency": latency,
        "determinism": determinism,
        "honest_boundary": boundary,
        "checks": checks,
        "checks_passed": sum(1 for c in checks if c["pass"]),
        "checks_total": len(checks),
        "all_checks": all_checks,
        "summary": {
            "all_checks": all_checks,
            "checks_passed": sum(1 for c in checks if c["pass"]),
            "checks_total": len(checks),
            "matrix_total": matrix_out["summary"]["total"],
            "matrix_matched": matrix_out["summary"]["matched_expected"],
            "positive_route_pass_score": 1.0,
            "negative_fail_score": 0.0,
            "verifier_ne_worker": True,
            "old_vouch_tip_score_zero": vouch["old_posts_score_zero"],
            "verify_cairn_schema": "qwg/cairn/1",
            "eval_set_hash": esh,
            "paper_results_reproduced": False,
            "script_runtime_seconds": round(elapsed, 3),
        },
    }
    _write_out(out_doc)

    print(f"checks: {out_doc['checks_passed']}/{out_doc['checks_total']} all_checks={all_checks}")
    for c in checks:
        print(f"  [{'PASS' if c['pass'] else 'FAIL'}] {c['name']}: {c['detail']}")
    print(f"matrix: {matrix_out['summary']['matched_expected']}/{matrix_out['summary']['total']} matched")
    print(f"latency: single-tx sim mean {latency['simulate_single_tx_us']['mean_us']} us; "
          f"8-case verify mean {latency['verify_result_payload_8cases_us']['mean_us']} us; "
          f"e2e verify->trust mean {latency['e2e_verify_cairn']['verify_to_trust_visible_total_ms']['mean_ms']} ms")
    print(f"eval_set_hash: {esh}")
    print(f"wrote {RESULTS_PATH}")
    print(f"runtime: {elapsed:.2f}s")
    return 0 if all_checks else 1


if __name__ == "__main__":
    raise SystemExit(main())
