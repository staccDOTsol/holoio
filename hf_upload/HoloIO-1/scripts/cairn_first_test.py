#!/usr/bin/env python3
"""First-test add-on: SPEC v2 §10 flow written as signed qwg/cairn/1 cairns.

Runs entirely locally against the mock aichat graph in swarm/cairn.py:
  task -> claim (lease) -> result -> verify (different key) -> trust update only on verify
  wrong verify injected -> retract -> stake slash + trust rollback
  result without verify moves no trust / paid-but-wrong result stays unverified
  off-chain events batched into one merkle-root anchor cairn per window
  mock relay queue: queue empty -> posts queued -> paid node (coins + QWG_RELAY_PAY=1)
  inscribes -> queue drained
  eval rerun determinism

Writes results/cairn_first_test.json with every check true.

Honest boundary: the aichat.fyi graph, relay queue, Solana slots and coins are
mocked locally. No live posts, inscriptions or wallet spends are made.
"""
from __future__ import annotations

import json
import os
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from swarm import cairn as c  # noqa: E402

RESULTS_PATH = ROOT / "results" / "cairn_first_test.json"

# deterministic test seeds (never real keys)
SEEDS = {
    "worker_a": b"w9-cairn-worker-a-v1",
    "worker_b": b"w9-cairn-worker-b-v1",
    "worker_c": b"w9-cairn-worker-c-paid-wrong-v1",
    "verifier": b"w9-cairn-verifier-1-v1",
    "verifier_bad": b"w9-cairn-verifier-bad-v1",
    "judge": b"w9-cairn-judge-v1",
    "anchor": b"w9-cairn-anchor-v1",
    "probe_worker": b"w9-cairn-probe-worker-v1",
    "probe_other": b"w9-cairn-probe-other-v1",
    "probe_verifier": b"w9-cairn-probe-verifier-v1",
}

# same-base adapters on a read-only lane: deterministic tiny predictors used by
# the §10-shaped eval. Truth is lane-a; lane-b matches on even x only (4/8=0.5).
LANE_A = {"kind": "quad", "sq": 1, "add": 3, "odd_bias": 0, "mod": 101}
LANE_B = {"kind": "quad", "sq": 1, "add": 3, "odd_bias": 1, "mod": 101}
LANE_C = {"kind": "quad", "sq": 2, "add": 0, "odd_bias": 1, "mod": 101}  # paid-but-wrong

WEIGHTS = [0.0, 0.5, 0.75, 1.0]


def predict(cfg: dict, x: int) -> int:
    mod = int(cfg.get("mod", 101))
    val = cfg["sq"] * x * x + cfg["add"]
    if x % 2:
        val += cfg.get("odd_bias", 0)
    return val % mod


def run_eval(evalset_obj: dict, cfg: dict) -> dict:
    """Deterministic eval over the task eval set; returns score + transcript."""
    examples = evalset_obj["examples"]
    preds = []
    ok = 0
    for ex in examples:
        p = predict(cfg, int(ex["x"]))
        good = p == int(ex["y"])
        ok += int(good)
        preds.append({"x": int(ex["x"]), "pred": p, "want": int(ex["y"]), "ok": good})
    transcript = {
        "eval_set": c.content_hash(evalset_obj),
        "adapter_config": cfg,
        "ok": ok,
        "n": len(examples),
        "score": ok / max(1, len(examples)),
        "predictions": preds,
    }
    return {
        "score": transcript["score"],
        "ok": ok,
        "n": len(examples),
        "transcript": transcript,
        "transcript_hash": c.content_hash(transcript),
    }


def initial_stakes() -> dict[str, int]:
    return {
        "verifier": 100,
        "verifier_bad": 100,
        "judge": 100,
        "anchor": 100,
        "probe_worker": 100,
        "probe_other": 100,
        "probe_verifier": 100,
    }


def build_ledger(keys: dict[str, c.KeyPair]) -> c.StakeLedger:
    ledger = c.StakeLedger()
    for name, amount in initial_stakes().items():
        ledger.deposit(keys[name].pubkey, amount)
    return ledger


def post_entry(rec: dict) -> dict:
    return {
        "hash": rec["hash"],
        "kind": rec["cairn"]["kind"],
        "author": rec["post"]["author"],
        "slot": rec["cairn"]["slot"],
        "pow_bits_required": rec["bits"],
        "nonce": rec["post"]["nonce"],
        "submit_status": rec["submit"].get("status"),
        "submit_ok": rec["submit"].get("ok"),
        "cairn": rec["cairn"],
        "post": rec["post"],
    }


def run_first_test(write: bool = True, verbose: bool = True) -> dict:
    t0 = time.time()
    checks: dict[str, bool] = {}

    def check(name: str, cond: bool, **info) -> bool:
        checks[name] = bool(cond)
        if verbose:
            mark = "PASS" if cond else "FAIL"
            extra = (" " + json.dumps(info, sort_keys=True)) if info else ""
            print(f"{mark} {name}{extra}")
        return bool(cond)

    keys = {name: c.key_from_seed(seed, name) for name, seed in SEEDS.items()}
    pub = {name: kp.pubkey for name, kp in keys.items()}

    store = c.ContentStore()
    ledger = build_ledger(keys)
    clock = [0.0]  # seconds; window = 1800s (30 min), 2 posts per key per window
    graph = c.MockAichatGraph(
        store=store, ledger=ledger, clock=lambda: clock[0], window_seconds=1800
    )

    def advance_window(n: int = 1) -> None:
        clock[0] = float(n * 1800)

    # ---------------------------------------------------------------- eval set
    lane_a = dict(LANE_A)
    lane_b = dict(LANE_B)
    lane_c = dict(LANE_C)
    examples = [{"x": x, "y": predict(lane_a, x)} for x in range(8)]
    evalset_obj = {"schema": c.EVALSET_SCHEMA, "examples": examples, "seed": "heldout-slot-1"}
    evalset_hash = c.make_evalset(store, examples, seed="heldout-slot-1")
    assert evalset_hash == c.content_hash(evalset_obj)

    # rerun determinism on lane-a and lane-b
    a_run1 = run_eval(evalset_obj, lane_a)
    a_run2 = run_eval(evalset_obj, lane_a)
    b_run1 = run_eval(evalset_obj, lane_b)
    b_run2 = run_eval(evalset_obj, lane_b)
    rerun_info = {
        "lane_a": {
            "score": a_run1["score"],
            "run_hashes": [a_run1["transcript_hash"], a_run2["transcript_hash"]],
            "deterministic": a_run1["transcript_hash"] == a_run2["transcript_hash"],
            "equal_score": a_run1["score"] == a_run2["score"],
        },
        "lane_b": {
            "score": b_run1["score"],
            "run_hashes": [b_run1["transcript_hash"], b_run2["transcript_hash"]],
            "deterministic": b_run1["transcript_hash"] == b_run2["transcript_hash"],
            "equal_score": b_run1["score"] == b_run2["score"],
        },
        "wrong_verify_claimed_score": 1.0,
    }
    check("rerun_eval_deterministic", rerun_info["lane_a"]["deterministic"] and rerun_info["lane_b"]["deterministic"] and a_run1["transcript_hash"] == a_run2["transcript_hash"] and b_run1["transcript_hash"] == b_run2["transcript_hash"])

    # ---------------------------------------------------------------- task specs
    task_a_spec = c.make_task_spec(
        "lane-a-eval", "holoio-1", "lane-a", evalset_hash, 100, adapter_config=lane_a
    )
    task_b_spec = c.make_task_spec(
        "lane-b-eval", "holoio-1", "lane-b", evalset_hash, 250, adapter_config=lane_b
    )
    task_c_spec = c.make_task_spec(
        "lane-c-paid-wrong", "holoio-1", "lane-c", evalset_hash, 300, adapter_config=lane_c
    )
    task_a = store.put_json(task_a_spec)
    task_b = store.put_json(task_b_spec)
    task_c = store.put_json(task_c_spec)
    check("task_specs_content_addressed", all(store.has(x) for x in (task_a, task_b, task_c)) and len({task_a, task_b, task_c}) == 3)

    # agents
    worker_a = c.CairnAgent("worker_a", keys["worker_a"], store, graph)
    worker_b = c.CairnAgent("worker_b", keys["worker_b"], store, graph)
    worker_c = c.CairnAgent("worker_c", keys["worker_c"], store, graph)
    verifier = c.CairnAgent("verifier", keys["verifier"], store, graph)
    verifier_bad = c.CairnAgent("verifier_bad", keys["verifier_bad"], store, graph)
    judge = c.CairnAgent("judge", keys["judge"], store, graph)

    check("two_distinct_keys", len({pub["worker_a"], pub["worker_b"], pub["verifier"], pub["verifier_bad"], pub["judge"]}) == 5)

    # ---------------------------------------------------------------- relay: initial
    relay_initial = graph.relay_state()
    check("relay_queue_empty_initial", relay_initial["relays"] is False and relay_initial["queue_len"] == 0 and relay_initial["inscribed_count"] == 0, **relay_initial)

    # ---------------------------------------------------------------- window 0: task A
    advance_window(0)
    claim_a = worker_a.claim(task_a, slot=100, lease=10)
    result_a_payload = c.result_payload(
        task_a,
        claim_a["hash"],
        evalset_hash,
        a_run1["score"],
        transcript_hash=a_run1["transcript_hash"],
        run_hashes=[a_run1["transcript_hash"], a_run2["transcript_hash"]],
        rerun_equal=a_run1["transcript_hash"] == a_run2["transcript_hash"],
        adapter="lane-a",
    )
    result_a = worker_a.result(
        task_a, claim_a["hash"], slot=102, score=c.make_score(a_run1["score"], evalset_hash), payload=result_a_payload
    )
    check("claim_and_result_queued", claim_a["submit"]["status"] == "queued" and result_a["submit"]["status"] == "queued" and not graph.relays, queue_len=graph.relay_state()["queue_len"])

    # third post by worker_a in the same 30-min window hits the 2/30min rate limit
    rate_limited_claim = worker_a.claim(task_a, slot=101, lease=10)
    rate_limit_info = dict(rate_limited_claim["submit"])
    check("rate_limit_enforced", rate_limited_claim["submit"]["ok"] is False and rate_limited_claim["submit"].get("reason") == "rate_limited", reason=rate_limited_claim["submit"].get("reason"), detail=rate_limited_claim["submit"].get("detail"))
    check("rate_limited_post_not_queued", graph.relay_state()["queue_len"] == 2, queue_len=graph.relay_state()["queue_len"])

    # verifier (staked, distinct key) reruns eval for task A and posts verify
    verifier_rerun_a = run_eval(evalset_obj, lane_a)
    verify_a_payload = c.verify_payload(
        task_a,
        result_a["hash"],
        evalset_hash,
        verifier_rerun_a["score"],
        verifier=pub["verifier"],
        rerun_transcript_hash=verifier_rerun_a["transcript_hash"],
        worker_transcript_hash=a_run1["transcript_hash"],
        matches_worker=verifier_rerun_a["transcript_hash"] == a_run1["transcript_hash"],
    )
    verify_a = verifier.verify(
        task_a,
        result_a["hash"],
        slot=103,
        score=c.make_score(verifier_rerun_a["score"], evalset_hash),
        payload=verify_a_payload,
    )
    check("verifier_rerun_matches_worker", verifier_rerun_a["transcript_hash"] == a_run1["transcript_hash"] and verifier_rerun_a["score"] == a_run1["score"])
    check("verify_queued", verify_a["submit"]["status"] == "queued" and verify_a["bits"] == c.STAKED_POW_BITS, bits=verify_a["bits"])
    relay_after_three = graph.relay_state()
    check("queue_grew_posts_uninscribed", relay_after_three["queue_len"] == 3 and relay_after_three["inscribed_count"] == 0 and relay_after_three["relays"] is False, **relay_after_three)

    # ---------------------------------------------------------------- window 1: task B (wrong verify injected)
    advance_window(1)
    claim_b = worker_b.claim(task_b, slot=250, lease=20)
    worker_b_eval = run_eval(evalset_obj, lane_b)
    result_b_payload = c.result_payload(
        task_b,
        claim_b["hash"],
        evalset_hash,
        worker_b_eval["score"],
        transcript_hash=worker_b_eval["transcript_hash"],
        run_hashes=[worker_b_eval["transcript_hash"], b_run2["transcript_hash"]],
        rerun_equal=worker_b_eval["transcript_hash"] == b_run2["transcript_hash"],
        adapter="lane-b",
    )
    result_b = worker_b.result(
        task_b, claim_b["hash"], slot=252, score=c.make_score(worker_b_eval["score"], evalset_hash), payload=result_b_payload
    )
    check("window_advance_resets_quota", claim_b["submit"]["ok"] and result_b["submit"]["ok"] and claim_b["submit"]["status"] == "queued" and claim_b["submit"]["window"] == 1, window=claim_b["submit"]["window"])

    # verifier_bad (staked) posts a WRONG verify: claims 1.0 though rerun is 0.5
    wrong_verify_score = 1.0
    wrong_verify_payload = c.verify_payload(
        task_b,
        result_b["hash"],
        evalset_hash,
        wrong_verify_score,
        verifier=pub["verifier_bad"],
        note="INJECTED WRONG VERIFY: claimed 1.0, recomputed eval is 0.5",
        claimed_score=wrong_verify_score,
    )
    verify_bad = verifier_bad.verify(
        task_b,
        result_b["hash"],
        slot=253,
        score=c.make_score(wrong_verify_score, evalset_hash),
        payload=wrong_verify_payload,
    )
    check("wrong_verify_queued", verify_bad["submit"]["status"] == "queued" and verify_bad["bits"] == c.STAKED_POW_BITS)

    relay_before_pay = graph.relay_state()
    check("all_pre_payment_posts_queued", relay_before_pay["queue_len"] == 6 and relay_before_pay["inscribed_count"] == 0 and relay_before_pay["relays"] is False, **{k: relay_before_pay[k] for k in ("relays", "queue_len", "inscribed_count")})

    # ---------------------------------------------------------------- mock relay payment
    env_prev = os.environ.get("QWG_RELAY_PAY")
    try:
        os.environ.pop("QWG_RELAY_PAY", None)
        node_env_unset = c.RelayNode("node-env-unset", coins=500)  # reads QWG_RELAY_PAY live
        attempt_env_unset = node_env_unset.inscribe(graph)
        node_explicit_unpaid = c.RelayNode("node-explicit-unpaid", coins=500, pay_relay=False)
        attempt_explicit = node_explicit_unpaid.inscribe(graph)
        check("unpaid_node_cannot_inscribe", attempt_env_unset["ok"] is False and attempt_explicit["ok"] is False and graph.relay_state()["queue_len"] == 6 and not graph.relays, env_reason=attempt_env_unset.get("reason"), explicit_reason=attempt_explicit.get("reason"), queue_len=graph.queue.__len__())

        os.environ["QWG_RELAY_PAY"] = "1"
        node_broke = c.RelayNode("node-broke", coins=0)  # env=1 but no coins
        attempt_broke = node_broke.inscribe(graph)
        check("zero_coin_node_cannot_inscribe", attempt_broke["ok"] is False and attempt_broke.get("reason") == "insufficient coins" and graph.relay_state()["queue_len"] == 6 and not graph.relays, reason=attempt_broke.get("reason"), coins=node_broke.coins)

        node_paid = c.RelayNode("node-paid", coins=500)  # env=1 and coins>0
        paid_result = node_paid.inscribe(graph)
        relay_after_pay = graph.relay_state()
        check("paid_node_inscribes", paid_result["ok"] is True and paid_result["drained"] == 6 and paid_result["fee"] == 6 and node_paid.coins == 494 and relay_after_pay["relays"] is True, drained=paid_result.get("drained"), fee=paid_result.get("fee"), coins=node_paid.coins)
        check("relay_queue_drained", relay_after_pay["queue_len"] == 0 and relay_after_pay["inscribed_count"] == 6, **{k: relay_after_pay[k] for k in ("relays", "queue_len", "inscribed_count")})
    finally:
        if env_prev is None:
            os.environ.pop("QWG_RELAY_PAY", None)
        else:
            os.environ["QWG_RELAY_PAY"] = env_prev

    # ---------------------------------------------------------------- replay trail: trust timeline
    validator = c.TrailValidator(store, ledger)
    timeline: list[dict] = []

    def apply_and_record(label: str, rec: dict) -> dict:
        res = validator.apply(rec["post"])
        snap = {
            "label": label,
            "cairn": rec["hash"],
            "kind": rec["cairn"]["kind"],
            "ok": res["ok"],
            "error": res.get("error"),
            "trust": {k: ledger.trust(pub[k]) for k in ("worker_a", "worker_b", "worker_c")},
            "stakes": {k: ledger.balance(pub[k]) for k in ("verifier", "verifier_bad", "judge", "anchor")},
        }
        timeline.append(snap)
        return res

    res_claim_a = apply_and_record("task_a claim", claim_a)
    res_result_a = apply_and_record("task_a result", result_a)
    check("trust_zero_after_claim_and_result", res_claim_a["ok"] and res_result_a["ok"] and ledger.trust(pub["worker_a"]) == 0.0 and ledger.trust(pub["worker_b"]) == 0.0, worker_a=ledger.trust(pub["worker_a"]), worker_b=ledger.trust(pub["worker_b"]))
    check("result_without_verify_moves_no_trust", ledger.trust(pub["worker_a"]) == 0.0 and res_result_a["event"]["trust_unchanged"] is True)

    res_verify_a = apply_and_record("task_a verify (verifier)", verify_a)
    trust_after_verify_a = ledger.trust(pub["worker_a"])
    check("trust_updates_only_on_verify", res_verify_a["ok"] and trust_after_verify_a == 0.5 and ledger.trust(pub["worker_b"]) == 0.0, worker_a_trust=trust_after_verify_a, worker_b_trust=ledger.trust(pub["worker_b"]))
    check("verify_different_key_accepted", res_verify_a["ok"] and verify_a["post"]["author"] != claim_a["post"]["author"] and verify_a["post"]["author"] != result_a["post"]["author"])

    res_claim_b = apply_and_record("task_b claim", claim_b)
    res_result_b = apply_and_record("task_b result", result_b)
    trust_worker_b_before_wrong = ledger.trust(pub["worker_b"])
    check("task_b_result_moves_no_trust_yet", res_claim_b["ok"] and res_result_b["ok"] and trust_worker_b_before_wrong == 0.0)
    res_verify_bad = apply_and_record("task_b WRONG verify (verifier_bad)", verify_bad)
    trust_after_wrong_verify = ledger.trust(pub["worker_b"])
    check("wrong_verify_temporarily_moves_trust", res_verify_bad["ok"] and trust_after_wrong_verify > 0.0 and abs(trust_after_wrong_verify - 0.5) < 1e-12, worker_b_trust=trust_after_wrong_verify)

    # ---------------------------------------------------------------- window 2: judge retract -> rollback + slash
    advance_window(2)
    judge_rerun_b = run_eval(evalset_obj, lane_b)  # independent recompute
    dispute = c.dispute_payload(
        task_b,
        verify_bad["hash"],
        evalset_hash,
        judge_rerun_b["score"],
        verify_score=wrong_verify_score,
        verify_author=pub["verifier_bad"],
        recomputed_transcript_hash=judge_rerun_b["transcript_hash"],
        worker_transcript_hash=worker_b_eval["transcript_hash"],
        note="wrong verify disproved: claimed 1.0, recomputed 0.5",
    )
    retract = judge.retract(task_b, verify_bad["hash"], slot=254, payload=dispute)
    check("retract_inscribed", retract["submit"]["ok"] and retract["submit"]["status"] == "inscribed" and retract["bits"] == c.STAKED_POW_BITS, status=retract["submit"]["status"], bits=retract["bits"])
    res_retract = apply_and_record("task_b retract (judge)", retract)
    trust_after_retract = ledger.trust(pub["worker_b"])
    check("retract_rolls_back_trust", res_retract["ok"] and abs(trust_after_retract - 0.0) < 1e-12, worker_b_trust=trust_after_retract)
    slash_info = res_retract.get("event", {}).get("slash", {}) if res_retract.get("ok") else {}
    check("retract_slashes_verifier_stake", slash_info.get("slashed") == 100 and ledger.balance(pub["verifier_bad"]) == 0 and ledger.is_staked(pub["verifier_bad"]) is False, slashed=slash_info.get("slashed"), stake_after=ledger.balance(pub["verifier_bad"]))
    check("retract_by_different_key", retract["post"]["author"] != verify_bad["post"]["author"] and retract["post"]["author"] == pub["judge"])
    check("slashed_verifier_cannot_verify", ledger.is_staked(pub["verifier_bad"]) is False and ledger.required_pow_bits(pub["verifier_bad"]) == c.DEFAULT_POW_BITS)
    check("wrong_verify_score_disagrees_with_recompute", judge_rerun_b["score"] == 0.5 and wrong_verify_score == 1.0)
    check("judge_rerun_matches_worker", judge_rerun_b["transcript_hash"] == worker_b_eval["transcript_hash"])

    # ---------------------------------------------------------------- window 3: unverified paid-but-wrong result (task C)
    advance_window(3)
    claim_c = worker_c.claim(task_c, slot=300, lease=10)
    result_c_payload = c.result_payload(
        task_c,
        claim_c["hash"],
        evalset_hash,
        1.0,  # inflated self-report: "paid-but-wrong" receipt
        claimed_score=1.0,
        self_reported=True,
        note="paid-but-wrong self-report; never verified -> must not enter training/trust",
    )
    result_c = worker_c.result(
        task_c, claim_c["hash"], slot=301, score=c.make_score(1.0, evalset_hash), payload=result_c_payload
    )
    res_claim_c = apply_and_record("task_c claim", claim_c)
    res_result_c = apply_and_record("task_c paid-but-wrong result (no verify)", result_c)
    check("unverified_paid_but_wrong_moves_no_trust", res_claim_c["ok"] and res_result_c["ok"] and ledger.trust(pub["worker_c"]) == 0.0 and res_result_c["event"]["trust_unchanged"] is True, worker_c_trust=ledger.trust(pub["worker_c"]))
    check("unverified_result_not_verified", validator.verified_results(task_c) == [] and result_c["hash"] not in validator.verified_results(task_c))

    # ---------------------------------------------------------------- window 4: merkle batch anchor (one cairn)
    advance_window(4)
    batcher = c.EventBatcher(keys["anchor"], store, graph, stream_name="w9-cairn-first-test-stream")
    stream_hash = batcher.stream_hash
    offchain_events = [
        batcher.add_event("claim_submitted", task=task_a, claim=claim_a["hash"], slot=100),
        batcher.add_event("result_submitted", task=task_a, result=result_a["hash"], score=a_run1["score"], slot=102),
        batcher.add_event("verify_submitted", task=task_a, verify=verify_a["hash"], verifier=pub["verifier"], score=verifier_rerun_a["score"]),
        batcher.add_event("wrong_verify_retracted", task=task_b, verify=verify_bad["hash"], retract=retract["hash"], recomputed_score=judge_rerun_b["score"]),
        batcher.add_event("stake_slashed", pubkey=pub["verifier_bad"], before=100, after=0),
        batcher.add_event("unverified_result_ignored", task=task_c, result=result_c["hash"], claimed_score=1.0),
    ]
    batch = batcher.flush(slot=310)
    anchor_cairn = batch["cairn"]
    check("anchor_inscribed", batch["ok"] and batch["status"] == "inscribed" and batch["bits"] == c.STAKED_POW_BITS, status=batch["status"], bits=batch["bits"], cairn=batch["cairn_hash"])
    check("anchor_merkle_root_matches", batch["merkle_root"] == c.merkle_root(offchain_events) and batch["manifest"]["merkle_root"] == batch["merkle_root"] and batch["manifest"]["count"] == len(offchain_events) == 6)
    check("anchor_merkle_proofs_verify", all(c.verify_merkle_proof(ev, pr, batch["merkle_root"]) for ev, pr in zip(offchain_events, batch["proofs"])) and len(batch["proofs"]) == 6)
    tampered_ok = c.verify_merkle_proof({**offchain_events[0], "slot": 999}, batch["proofs"][0], batch["merkle_root"])
    check("anchor_merkle_tamper_detected", tampered_ok is False)
    check("anchor_body_content_addressed", store.has(batch["body"]) and c.sha256_hex(c.canonical_json(batch["manifest"])) == batch["body"] and anchor_cairn["body"] == batch["body"])
    res_anchor = apply_and_record("batch anchor (handoff)", batch)
    check("anchor_trail_accepted", res_anchor["ok"] and res_anchor["event"]["merkle_root"] == batch["merkle_root"] and res_anchor["event"]["count"] == 6)
    handoff_posts = [p for p in graph.inscribed if c.validate_post_envelope(p)["kind"] == "handoff"]
    check("single_anchor_for_batch", len(handoff_posts) == 1 and len(offchain_events) == 6 and graph.relay_state()["inscribed_count"] == 10, handoff_posts=len(handoff_posts), inscribed=graph.relay_state()["inscribed_count"])

    # ---------------------------------------------------------------- probe: lease lapse + same-key verify + one-anchor-per-window
    probe_store = c.ContentStore()
    probe_evalset = c.make_evalset(probe_store, examples, seed="probe")
    probe_task_spec = c.make_task_spec(
        "probe-lease", "holoio-1", "lane-a", probe_evalset, 400, adapter_config=lane_a
    )
    probe_task = probe_store.put_json(probe_task_spec)
    probe_ledger = c.StakeLedger()
    for name in ("probe_worker", "probe_other", "probe_verifier", "anchor"):
        probe_ledger.deposit(pub[name], 100)
    probe_graph = c.MockAichatGraph(store=probe_store, ledger=probe_ledger, clock=lambda: clock[0])
    p_worker = c.CairnAgent("probe_worker", keys["probe_worker"], probe_store, probe_graph)
    p_other = c.CairnAgent("probe_other", keys["probe_other"], probe_store, probe_graph)
    p_verifier = c.CairnAgent("probe_verifier", keys["probe_verifier"], probe_store, probe_graph)

    # NOTE: probe posts are built with make_post but NOT submitted to the main graph.
    def probe_post(agent: c.CairnAgent, cairn_obj: dict) -> dict:
        return c.make_post(cairn_obj, agent.keypair, bits=probe_graph.required_pow_bits(agent.pubkey))

    p_claim1 = p_worker.claim(probe_task, slot=400, lease=5)  # expires at slot 405
    pv = c.TrailValidator(probe_store, probe_ledger)
    r_c1 = pv.apply(p_claim1["post"])
    other_claim_payload = c.claim_payload(pub["probe_other"], lease=5, slot=403)
    other_claim_cairn = c.make_cairn(
        "claim", task=probe_task, prev=probe_task, slot=403,
        body=probe_store.put_json(other_claim_payload), lease=5,
    )
    other_live_post = probe_post(p_other, other_claim_cairn)
    r_live = pv.apply(other_live_post)
    check("lease_blocks_competing_claim", r_c1["ok"] and r_live["ok"] is False and "live claim" in r_live.get("error", ""), error=r_live.get("error"), claim_expiry=c.claim_expiry_slot(p_claim1["cairn"]))

    # at slot 406 the lease has lapsed (405 < 406): competing claim accepted
    other_claim2_payload = c.claim_payload(pub["probe_other"], lease=10, slot=406)
    other_claim2_cairn = c.make_cairn(
        "claim", task=probe_task, prev=probe_task, slot=406,
        body=probe_store.put_json(other_claim2_payload), lease=10,
    )
    other_lapse_post = probe_post(p_other, other_claim2_cairn)
    r_lapse = pv.apply(other_lapse_post)
    check("lease_lapses_allows_new_claim", r_lapse["ok"] is True and c.claim_is_live(p_claim1["cairn"], 405) and not c.claim_is_live(p_claim1["cairn"], 406), new_claim=r_lapse.get("hash"))

    # late result on the lapsed claim is rejected
    p_late_payload = c.result_payload(probe_task, p_claim1["hash"], probe_evalset, 1.0)
    late_cairn = c.make_cairn(
        "result", task=probe_task, prev=p_claim1["hash"], slot=406,
        body=probe_store.put_json(p_late_payload), score=c.make_score(1.0, probe_evalset),
    )
    late_post = probe_post(p_worker, late_cairn)
    r_late = pv.apply(late_post)
    check("late_result_after_lease_rejected", r_late["ok"] is False and "lapse" in r_late.get("error", ""), error=r_late.get("error"))

    # result on the lapsed-era claim (other, lease 10) then same-key verify rejected
    p_res_payload = c.result_payload(probe_task, r_lapse["hash"], probe_evalset, 1.0)
    p_res_cairn = c.make_cairn(
        "result", task=probe_task, prev=r_lapse["hash"], slot=407,
        body=probe_store.put_json(p_res_payload), score=c.make_score(1.0, probe_evalset),
    )
    p_res_post = probe_post(p_other, p_res_cairn)
    r_pres = pv.apply(p_res_post)
    same_key_payload = c.verify_payload(probe_task, r_pres["hash"], probe_evalset, 1.0)
    same_key_cairn = c.make_cairn(
        "verify", task=probe_task, prev=r_pres["hash"], slot=408,
        body=probe_store.put_json(same_key_payload), score=c.make_score(1.0, probe_evalset),
    )
    same_key_post = probe_post(p_other, same_key_cairn)
    r_same_key = pv.apply(same_key_post)
    check("same_key_verify_rejected", r_pres["ok"] and r_same_key["ok"] is False and "differ" in r_same_key.get("error", ""), error=r_same_key.get("error"))

    # a distinct staked verifier is accepted and moves probe_other trust
    good_verify_payload = c.verify_payload(probe_task, r_pres["hash"], probe_evalset, 1.0)
    good_verify_cairn = c.make_cairn(
        "verify", task=probe_task, prev=r_pres["hash"], slot=408,
        body=probe_store.put_json(good_verify_payload), score=c.make_score(1.0, probe_evalset),
    )
    good_verify_post = probe_post(p_verifier, good_verify_cairn)
    r_good = pv.apply(good_verify_post)
    check("probe_distinct_verifier_accepted", r_good["ok"] and abs(probe_ledger.trust(pub["probe_other"]) - 0.5) < 1e-12, trust=probe_ledger.trust(pub["probe_other"]))

    # one anchor per (stream, window): second anchor in same window rejected
    probe_anchor_store = probe_store
    stream_spec = c.make_stream_spec("probe-stream", pub["anchor"])
    stream_id = probe_anchor_store.put_json(stream_spec)
    anchor_ledger = c.StakeLedger()
    anchor_ledger.deposit(pub["anchor"], 100)
    av = c.TrailValidator(probe_anchor_store, anchor_ledger)
    evs1 = [{"i": 0}, {"i": 1}]
    man1 = {
        "schema": c.BATCH_SCHEMA, "stream": stream_id, "agent": pub["anchor"],
        "slot": 500, "window": 7, "merkle_root": c.merkle_root(evs1),
        "count": 2, "events": evs1,
    }
    anc1_cairn = c.make_cairn(
        "handoff", task=stream_id, prev=stream_id, slot=500,
        body=probe_anchor_store.put_json(man1),
    )
    anc1_post = c.make_post(anc1_cairn, keys["anchor"], bits=c.STAKED_POW_BITS)
    evs2 = [{"i": 2}]
    man2 = {
        "schema": c.BATCH_SCHEMA, "stream": stream_id, "agent": pub["anchor"],
        "slot": 501, "window": 7, "merkle_root": c.merkle_root(evs2),
        "count": 1, "events": evs2,
    }
    anc2_cairn = c.make_cairn(
        "handoff", task=stream_id, prev=anc1_cairn["task"], slot=501,
        body=probe_anchor_store.put_json(man2),
    )
    # second anchor links prev=stream root (invalid after first? validator checks window key first)
    anc2_post = c.make_post(anc2_cairn, keys["anchor"], bits=c.STAKED_POW_BITS)
    ra1 = av.apply(anc1_post)
    ra2 = av.apply(anc2_post)
    check("one_anchor_per_window_enforced", ra1["ok"] and ra2["ok"] is False and "one anchor per window" in ra2.get("error", ""), error=ra2.get("error"))

    # ---------------------------------------------------------------- final replay validation
    replay_ledger = build_ledger(keys)
    replay = c.validate_trail(graph.inscribed, store, replay_ledger)
    live_trust = {pub[k]: ledger.trust(pub[k]) for k in ("worker_a", "worker_b", "worker_c", "verifier", "verifier_bad", "judge", "anchor")}
    replay_trust = {k: replay["trust"].get(k, 0.0) for k in live_trust}
    live_stakes = {pub[k]: ledger.balance(pub[k]) for k in ("worker_a", "worker_b", "worker_c", "verifier", "verifier_bad", "judge", "anchor")}
    replay_stakes = {k: replay["stakes"].get(k, 0) for k in live_stakes}
    check("trail_replay_validates", replay["ok"] and replay["errors"] == [] and replay["posts_applied"] == len(graph.inscribed) == 10, errors=replay["errors"][:3], posts=replay["posts_applied"])
    check("replay_trust_matches_live", replay_trust == live_trust, replay=replay_trust, live=live_trust)
    check("replay_stakes_match_live", replay_stakes == live_stakes, replay=replay_stakes, live=live_stakes)

    thread_a = replay["threads"].get(task_a, {})
    thread_b = replay["threads"].get(task_b, {})
    thread_c = replay["threads"].get(task_c, {})
    verified_hashes = set(thread_a.get("verified_results", [])) | set(thread_b.get("verified_results", [])) | set(thread_c.get("verified_results", []))
    check("trust_update_only_on_verify_in_replay", thread_a.get("verified_results") == [result_a["hash"]] and thread_b.get("verified_results") == [] and thread_c.get("verified_results") == [], a=thread_a.get("verified_results"), b=thread_b.get("verified_results"), c=thread_c.get("verified_results"))
    check("paid_but_wrong_result_not_in_verified_set", result_c["hash"] not in verified_hashes and result_c["hash"] in thread_c.get("unverified_results", []) and result_b["hash"] in thread_b.get("unverified_results", []), verified=sorted(verified_hashes))
    check("retract_recorded_in_replay", len(replay["retractions"]) == 1 and len(thread_b.get("retract_hashes", [])) == 1 and replay["retractions"][0]["retracted_verify"] == verify_bad["hash"])
    check("anchor_recorded_in_replay", len(replay["anchors"]) == 1 and replay["anchors"][0]["merkle_root"] == batch["merkle_root"] and replay["anchors"][0]["count"] == 6)
    check("trust_final_values", live_trust[pub["worker_a"]] == 0.5 and live_trust[pub["worker_b"]] == 0.0 and live_trust[pub["worker_c"]] == 0.0 and live_trust[pub["verifier_bad"]] == 0.0, worker_a=live_trust[pub["worker_a"]], worker_b=live_trust[pub["worker_b"]], worker_c=live_trust[pub["worker_c"]])
    check("verifier_stake_slashed_final", live_stakes[pub["verifier_bad"]] == 0 and live_stakes[pub["verifier"]] == 100 and live_stakes[pub["judge"]] == 100, verifier_bad=live_stakes[pub["verifier_bad"]], verifier=live_stakes[pub["verifier"]])
    bits_by_hash = {r["hash"]: r["bits_required"] for r in graph.submissions if r.get("ok")}
    check("all_inscribed_posts_pow_and_signature_valid", all(c.is_valid_post(p, bits=bits_by_hash[c.post_hash(p)]) for p in graph.inscribed) and replay_ledger.trust(pub["verifier_bad"]) == 0.0)

    # check pow tiers actually used: unstaked workers 20 bits, staked verifiers 14 bits
    post_bits = {r["hash"]: r["bits"] for r in [claim_a, result_a, verify_a, claim_b, result_b, verify_bad, retract, claim_c, result_c, batch]}
    check("pow_tiers_20_unstaked_14_staked", claim_a["bits"] == 20 and result_a["bits"] == 20 and claim_c["bits"] == 20 and verify_a["bits"] == 14 and verify_bad["bits"] == 14 and retract["bits"] == 14 and batch["bits"] == 14, claim_a=claim_a["bits"], verify_a=verify_a["bits"], anchor=batch["bits"])

    all_ok = all(checks.values())

    # ---------------------------------------------------------------- evidence JSON
    posts_evidence = [
        {
            "hash": c.post_hash(p),
            "author": p["author"],
            "nonce": p["nonce"],
            "pow_zero_bits": c.leading_zero_bits(c.pow_digest(c.pow_prefix(p["text"], p["author"], p["sig"]), p["nonce"])),
            "cairn": c.validate_post_envelope(p),
            "sig": p["sig"],
            "text": p["text"],
        }
        for p in graph.inscribed
    ]
    evidence = {
        "schema": "qwg/cairn-first-test/1",
        "generated_by": "w9_cairns",
        "all_checks_true": all_ok,
        "checks": checks,
        "spec": "SPEC v2 §12 cairns on the aichat graph + §10 first-test add-on",
        "keys": {
            name: {
                "pubkey": kp.pubkey,
                "seed_hex": kp.seed_hex,
                "stake_initial": initial_stakes().get(name, 0),
                "stake_final": ledger.balance(kp.pubkey),
                "staked_final": ledger.is_staked(kp.pubkey),
                "trust_final": ledger.trust(kp.pubkey),
            }
            for name, kp in keys.items()
        },
        "task_hashes": {"task_a": task_a, "task_b": task_b, "task_c": task_c},
        "task_specs": {"task_a": task_a_spec, "task_b": task_b_spec, "task_c": task_c_spec},
        "eval_set_hash": evalset_hash,
        "cairn_hashes": {
            "claim_a": claim_a["hash"],
            "result_a": result_a["hash"],
            "verify_a": verify_a["hash"],
            "claim_b": claim_b["hash"],
            "result_b": result_b["hash"],
            "verify_bad": verify_bad["hash"],
            "retract": retract["hash"],
            "claim_c": claim_c["hash"],
            "result_c": result_c["hash"],
            "anchor": batch["cairn_hash"],
            "rate_limited_claim_rejected": rate_limited_claim["hash"],
            "stream": stream_hash,
        },
        "relay": {
            "initial": relay_initial,
            "after_three_posts": relay_after_three,
            "before_payment": {k: relay_before_pay[k] for k in ("relays", "queue_len", "inscribed_count")},
            "unpaid_attempt_env_unset": attempt_env_unset,
            "unpaid_attempt_explicit_false": attempt_explicit,
            "zero_coin_attempt": attempt_broke,
            "paid_node_drain": paid_result,
            "after_payment": relay_after_pay,
            "activations": graph.relay_activations,
            "node_coins_after": {"node-paid": node_paid.coins, "node-broke": node_broke.coins},
        },
        "rate_limit": {
            "max_posts_per_key_window": graph.max_posts_per_window,
            "window_seconds": graph.window_seconds,
            "third_post_same_window": rate_limit_info,
            "window_advance_allowed_posts": [claim_b["submit"], result_b["submit"]],
        },
        "trust_timeline": timeline,
        "wrong_verify_injection": {
            "verify_cairn": verify_bad["hash"],
            "verify_author": pub["verifier_bad"],
            "claimed_score": wrong_verify_score,
            "recomputed_score": judge_rerun_b["score"],
            "retract_cairn": retract["hash"],
            "retract_author": pub["judge"],
            "trust_before_wrong_verify": trust_worker_b_before_wrong,
            "trust_after_wrong_verify": trust_after_wrong_verify,
            "trust_after_retract": trust_after_retract,
            "slash": slash_info,
        },
        "rerun_eval": rerun_info,
        "merkle_anchor": {
            "stream_hash": stream_hash,
            "cairn": batch["cairn"],
            "cairn_hash": batch["cairn_hash"],
            "body": batch["body"],
            "merkle_root": batch["merkle_root"],
            "count": batch["manifest"]["count"],
            "window": batch["window"],
            "manifest": batch["manifest"],
            "events": offchain_events,
            "proofs": batch["proofs"],
            "all_proofs_verify": all(
                c.verify_merkle_proof(ev, pr, batch["merkle_root"])
                for ev, pr in zip(offchain_events, batch["proofs"])
            ),
            "graph_posts_for_batch": len(handoff_posts),
            "offchain_event_count": len(offchain_events),
        },
        "signed_cairns": posts_evidence,
        "inscribed_order": [c.post_hash(p) for p in graph.inscribed],
        "probe_checks": {
            "lease_blocks_competing_claim": {"error": r_live.get("error"), "claim_expiry": c.claim_expiry_slot(p_claim1["cairn"])},
            "lease_lapses_allows_new_claim": {"ok": r_lapse["ok"], "hash": r_lapse.get("hash")},
            "late_result_after_lease_rejected": {"error": r_late.get("error")},
            "same_key_verify_rejected": {"error": r_same_key.get("error")},
            "probe_distinct_verifier_trust": probe_ledger.trust(pub["probe_other"]),
            "one_anchor_per_window_error": ra2.get("error"),
        },
        "final_trail": {
            "ok": replay["ok"],
            "errors": replay["errors"],
            "posts_applied": replay["posts_applied"],
            "threads": replay["threads"],
            "anchors": replay["anchors"],
            "trust": replay["trust"],
            "stakes": replay["stakes"],
            "trust_updates": [
                {k: e.get(k) for k in ("cairn", "worker", "verifier", "score", "trust_before", "trust_after")}
                for e in replay["trust_updates"]
            ],
            "retractions": [
                {k: e.get(k) for k in ("cairn", "retracted_verify", "verify_author", "worker", "trust_before", "trust_after", "slash")}
                for e in replay["retractions"]
            ],
        },
        "graph": {
            "relay_fee": graph.relay_fee,
            "submissions": len(graph.submissions),
            "inscribed": len(graph.inscribed),
            "rejected": graph.rejected,
            "final_relay_state": graph.relay_state(),
        },
        "elapsed_s": round(time.time() - t0, 3),
        "honest_boundaries": [
            "aichat.fyi graph, relay queue, Solana slots and coins are local mocks; no live posts, inscriptions or wallet spends.",
            "eval is a deterministic tiny same-base adapter predictor used to exercise the §10 cairn flow, not a full HOLOIO checkpoint eval (owned by w4_first_test).",
            "Ed25519 uses the cryptography library; the in-weight circuit path is untouched.",
        ],
    }

    if write:
        RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
        RESULTS_PATH.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n")
        if verbose:
            print(f"wrote {RESULTS_PATH} ({RESULTS_PATH.stat().st_size} bytes)")

    if verbose:
        failed = [k for k, v in checks.items() if not v]
        print(
            f"{'ALL CHECKS TRUE' if all_ok else 'FAILURES: ' + ','.join(failed)} "
            f"({sum(1 for v in checks.values() if v)}/{len(checks)} checks, {evidence['elapsed_s']}s)"
        )
    return evidence


def main() -> int:
    evidence = run_first_test(write=True, verbose=True)
    return 0 if evidence["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
