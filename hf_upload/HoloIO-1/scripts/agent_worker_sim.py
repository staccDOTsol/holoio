#!/usr/bin/env python3
"""Simulation evidence for w26_skydive_worker: generic outside agent loop on cairns.

Simulates, with no privileged APIs and no network/wallet spends:
  1. three agents competing for open tasks; trust moves only on verify
  2. duplicate claim race rejection while a lease is live
  3. lease lapse + steal; late result from the lapsed claimant is rejected
  4. wrong result retract + stake slash; colluding bad verify retract + slash
  5. swarm graph settings: PoW bits (8/14/20), anonymous 2/30min window,
     staked swarm 60/min token-bucket burst + refill, 2000-byte cap
  6. relay payment queue (QWG_RELAY=1 + QWG_RELAY_PAY=1) and 1-min anchor windows

Writes results/agent_worker_sim.json.
"""
from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from swarm.agent_worker import (  # noqa: E402
    ANCHOR_WINDOW_SECONDS,
    ANCHOR_WINDOW_SLOTS,
    CAIRN_SCHEMA,
    SPEC_V4_PARAMS,
    AgentWorker,
    Cairn,
    ContentStore,
    Ed25519Key,
    InscribedGraphView,
    MockAIChatGraph,
    MockSwarmRegistry,
    PublicGraphView,
    RelayNode,
    Score,
    TaskSpec,
    VerifierAgent,
    anchor_windows,
    canonical_json,
    derive_state,
    leading_zero_bits,
    make_signed_post,
    post_task,
    pow_digest,
    sha256_hex,
)

RESULTS_DIR = os.path.join(ROOT, "results")
OUT_PATH = os.path.join(RESULTS_DIR, "agent_worker_sim.json")


# ---------------------------------------------------------------------------
# Toy task domain: deterministic byte/model eval (Old Faithful style eval set)
# ---------------------------------------------------------------------------


def toy_eval(task: dict, payload) -> float:
    dataset = task["dataset"]
    answers = payload.get("answers", {}) if isinstance(payload, dict) else {}
    correct = sum(1 for item in dataset if answers.get(item["input"]) == item["expected"])
    return correct / len(dataset)


def honest_work(task: dict) -> dict:
    return {"answers": {item["input"]: item["expected"] for item in task["dataset"]}}


def bad_work(task: dict) -> dict:
    return {"answers": {item["input"]: "wrong-answer" for item in task["dataset"]}}


def make_task(idx: int, *, lease_slots: int = 150, n_items: int = 4, domain: str = "old-faithful-slot-eval") -> TaskSpec:
    eval_set = sha256_hex(f"old-faithful:eval-set:{domain}:{idx}")
    dataset = tuple(
        {
            "input": f"{domain}:{idx}:item:{i}",
            "expected": f"ans-{sha256_hex(f'{domain}:{idx}:{i}')[:8]}",
        }
        for i in range(n_items)
    )
    return TaskSpec(
        domain=domain,
        eval_set=eval_set,
        dataset=dataset,
        score_bar=0.8,
        tolerance=0.02,
        lease_slots=lease_slots,
    )


def ema_trace(scores: list[float], alpha: float = 0.5) -> float:
    value = 0.0
    for score in scores:
        value = round((1.0 - alpha) * value + alpha * score, 6)
    return value


# ---------------------------------------------------------------------------
# Simulation world
# ---------------------------------------------------------------------------


class Sim:
    def __init__(self, env: dict[str, str] | None = None) -> None:
        self.registry = MockSwarmRegistry()
        if env is None:
            env = {"QWG_RELAY": "1", "QWG_RELAY_PAY": "1"}
        self.graph = MockAIChatGraph(registry=self.registry, env=env)
        self.store = ContentStore()
        self.paid = self.graph.relay_node.can_inscribe
        self.view = InscribedGraphView(self.graph) if self.paid else PublicGraphView(self.graph)
        self.keys: dict[str, Ed25519Key] = {}

    def key(self, name: str, *, staked: bool = True, swarm: bool = True, stake: int = 100) -> Ed25519Key:
        key = Ed25519Key(f"w26-skydive:{name}")
        self.keys[name] = key
        self.registry.register(key, name, staked=staked, swarm=swarm, stake=stake)
        return key

    def worker(self, name: str, *, work_fn=honest_work, eval_fn=toy_eval, view=None, **kw) -> AgentWorker:
        return AgentWorker(
            self.keys[name],
            self.view if view is None else view,
            self.store,
            work_fn=work_fn,
            eval_fn=eval_fn,
            name=f"agent-{name}",
            **kw,
        )

    def verifier(self, name: str, *, eval_fn=toy_eval, view=None, colluding: bool = False, **kw) -> VerifierAgent:
        return VerifierAgent(
            self.keys[name],
            self.view if view is None else view,
            self.store,
            eval_fn=eval_fn,
            name=f"verifier-{name}",
            colluding=colluding,
            **kw,
        )

    def post_task(self, spec: TaskSpec, slot: int) -> dict:
        return post_task(self.keys["issuer"], self.graph, spec, slot=slot)

    def derive(self, reference_eval=toy_eval) -> dict:
        return derive_state(
            self.graph.read_trail(),
            self.registry.public(),
            SPEC_V4_PARAMS,
            store=self.store,
            reference_eval=reference_eval,
        )

    def rejected_for(self, state: dict, post_hash: str) -> list[dict]:
        return [r for r in state["rejected"] if r.get("post_hash") == post_hash]


# ---------------------------------------------------------------------------
# Scenario 1: three agents competing for tasks; trust only on verify
# ---------------------------------------------------------------------------


def scenario_three_agents() -> dict:
    sim = Sim()
    sim.key("issuer", stake=0)
    for name in ("a", "b", "c", "v1", "v2"):
        sim.key(name, stake=100)

    tasks = [make_task(i) for i in range(6)]
    for spec in tasks:
        sim.post_task(spec, 100)
    task_ids = {spec.hash() for spec in tasks}

    workers = {name: sim.worker(name) for name in ("a", "b", "c")}
    runs: list[dict] = []
    for slot in (101, 102):
        for name in ("a", "b", "c"):
            runs.append(workers[name].run_once(slot))

    pre = sim.derive()
    trust_before = {name: pre["trust"].get(workers[name].pubkey, 0.0) for name in workers}
    pre_results = [r for r in pre["results"] if r["valid"]]
    pre_verifies = [v for v in pre["verifies"] if v["valid"]]

    v1 = sim.verifier("v1")
    v2 = sim.verifier("v2")
    verify_actions = v1.verify_results(110) + v2.verify_results(111)

    post = sim.derive()
    results_per_agent = {
        name: sum(1 for r in post["results"] if r["valid"] and r["author"] == workers[name].pubkey)
        for name in workers
    }
    verifies_per_result: dict[str, list[str]] = {}
    for verify in post["verifies"]:
        if verify["valid"] and not verify["retracted"]:
            verifies_per_result.setdefault(verify["result_id"], []).append(verify["author"])
    verified_counts = sorted(len(v) for v in verifies_per_result.values())
    distinct_verifiers = all(len(set(authors)) == len(authors) for authors in verifies_per_result.values())
    trust_after = {name: post["trust"].get(workers[name].pubkey, 0.0) for name in workers}
    expected_trust = ema_trace([1.0] * 4, SPEC_V4_PARAMS.trust_alpha)

    claimed_tasks = [c["task"] for c in post["claims"] if c.get("valid")]
    duplicate_rejects = [r for r in post["rejected"] if r["reason"] == "duplicate_claim_live_lease"]

    evidence = {
        "tasks_posted": len(tasks),
        "agents": {name: workers[name].pubkey for name in workers},
        "runs": [
            {"agent": r["agent"], "slot": r["slot"], "status": r["status"], "task_id": r.get("task_id"), "claim_id": r.get("claim_id"), "result_id": r.get("result_id")}
            for r in runs
        ],
        "claims_accepted": len(claimed_tasks),
        "claims_per_task": {tid: claimed_tasks.count(tid) for tid in sorted(task_ids)},
        "duplicate_claim_rejections": len(duplicate_rejects),
        "results_valid_before_verify": len(pre_results),
        "verifies_valid_before": len(pre_verifies),
        "trust_before_verify": trust_before,
        "verify_actions": len(verify_actions),
        "results_valid_after_verify": sum(1 for r in post["results"] if r["valid"]),
        "results_per_agent": results_per_agent,
        "verifies_valid": sum(1 for v in post["verifies"] if v["valid"]),
        "verifies_per_result_counts": verified_counts,
        "distinct_verifiers_per_result": distinct_verifiers,
        "k_required": SPEC_V4_PARAMS.k,
        "trust_after_verify": trust_after,
        "expected_trust_after_4_verifies": expected_trust,
        "trust_history_len": len(post["trust_history"]),
        "trust_history_sample": post["trust_history"][:2],
    }
    checks = {
        "all_six_tasks_claimed_once": len(claimed_tasks) == 6 and all(claimed_tasks.count(t) == 1 for t in task_ids),
        "three_agents_each_solved_two": all(results_per_agent[n] == 2 for n in workers),
        "no_duplicate_claims_in_competing_run": len(duplicate_rejects) == 0,
        "results_alone_move_no_trust": all(v == 0.0 for v in trust_before.values()),
        "no_verifies_before_verifier_ran": len(pre_verifies) == 0,
        "trust_moved_only_after_verify": all(v > 0.0 for v in trust_after.values()),
        "two_distinct_verifies_per_result": verified_counts == [2, 2, 2, 2, 2, 2] and distinct_verifiers,
        "trust_matches_ema_of_four_verifies": all(abs(v - expected_trust) < 1e-9 for v in trust_after.values()),
        "trust_history_one_entry_per_verify": len(post["trust_history"]) == 12,
    }
    return {"evidence": evidence, "checks": checks}


# ---------------------------------------------------------------------------
# Scenario 2: duplicate claim race rejected while lease is live
# ---------------------------------------------------------------------------


def scenario_duplicate_claim_rejection() -> dict:
    sim = Sim()
    sim.key("issuer", stake=0)
    for name in ("a", "b", "c", "v1", "v2"):
        sim.key(name, stake=100)
    task = make_task(20, lease_slots=50)
    sim.post_task(task, 200)
    tid = task.hash()
    workers = {name: sim.worker(name) for name in ("a", "b", "c")}

    sim.graph.set_slot(201)
    attempts = {name: workers[name].post_claim(tid, 201) for name in ("a", "b", "c")}
    after_attempts = sim.derive()
    accepted = [c for c in after_attempts["claims"] if c["task"] == tid and c["valid"]]
    duplicate_rejects = [r for r in after_attempts["rejected"] if r["reason"] == "duplicate_claim_live_lease"]
    winner = next(name for name in ("a", "b", "c") if attempts[name]["claim_id"] == accepted[0]["id"])
    losers = [name for name in ("a", "b", "c") if name != winner]

    skip_results = {name: workers[name].claim_if_free(tid, 201) for name in ("a", "b", "c")}

    task_dict = after_attempts["tasks"][tid]
    winner_result = workers[winner].submit_result(
        tid, accepted[0]["id"], 202, payload=honest_work(task_dict)
    )

    loser_attempts: list[dict] = []
    for name in losers:
        loser_claim_id = attempts[name]["claim_id"]
        # A blind loser posts a result against its rejected claim (graph accepts
        # the signed post; the trail reducer rejects it).
        payload = honest_work(task_dict)
        body = sim.store.put(payload)
        score = Score(value=1.0, eval_set=task_dict["eval_set"], tolerance=task_dict["tolerance"])
        cairn = Cairn(kind="result", task=tid, prev=loser_claim_id, slot=202, body=body, score=score)
        post = make_signed_post(workers[name].key, cairn, int(sim.view.profile(workers[name].pubkey)["pow_bits"]))
        post_res = sim.view.post(post)
        loser_attempts.append(
            {
                "agent": f"agent-{name}",
                "forged_result_id": cairn.hash(),
                "graph_status": post_res.get("status"),
                "reject_reason": (sim.rejected_for(sim.derive(), cairn.hash()) or [{}])[0].get("reason"),
            }
        )

    mid = sim.derive()
    mid_rejects = [r for r in mid["rejected"] if r["reason"] == "duplicate_claim_live_lease"]
    mid_valid_results = [r for r in mid["results"] if r["valid"] and r["task"] == tid]

    v1 = sim.verifier("v1")
    v2 = sim.verifier("v2")
    v1.verify_results(205)
    v2.verify_results(206)
    final = sim.derive()
    trust = {name: final["trust"].get(workers[name].pubkey, 0.0) for name in workers}

    evidence = {
        "task_id": tid,
        "attempted_claim_authors": [attempts[n]["claim_id"] for n in ("a", "b", "c")],
        "graph_accepted_posts": sum(1 for n in attempts if attempts[n]["ok"]),
        "accepted_claims": len(accepted),
        "winner": f"agent-{winner}",
        "holder": accepted[0]["author"],
        "duplicate_rejections": [
            {"post_hash": r["post_hash"], "reason": r["reason"], "holder": r.get("holder"), "holder_deadline": r.get("holder_deadline")}
            for r in duplicate_rejects
        ],
        "duplicate_rejection_count": len(duplicate_rejects),
        "claim_if_free_results": {f"agent-{n}": {"status": skip_results[n]["status"], "holder": skip_results[n].get("holder")} for n in skip_results},
        "winner_result_status": winner_result["status"],
        "loser_forged_results": loser_attempts,
        "reducer_duplicate_rejects_after_losers": len(mid_rejects),
        "valid_results_for_task_before_verify": len(mid_valid_results),
        "trust_after_verify": trust,
    }
    checks = {
        "three_keys_posted_three_claims": sum(1 for n in attempts if attempts[n]["ok"]) == 3,
        "exactly_one_claim_accepted": len(accepted) == 1,
        "two_duplicate_claims_rejected_by_trail": len(duplicate_rejects) == 2,
        "all_duplicate_reasons_live_lease": all(r["reason"] == "duplicate_claim_live_lease" for r in duplicate_rejects),
        "claim_if_free_skips_live_lease": all(skip_results[n]["status"] == "skipped_live_lease" for n in skip_results),
        "loser_forged_results_rejected": all(a["reject_reason"] == "result_prev_not_claim" for a in loser_attempts),
        "one_valid_result_wins": len(mid_valid_results) == 1 and mid_valid_results[0]["author"] == workers[winner].pubkey,
        "trust_only_for_winner": trust[winner] > 0.0 and all(trust[n] == 0.0 for n in losers),
    }
    return {"evidence": evidence, "checks": checks}


# ---------------------------------------------------------------------------
# Scenario 3: lease lapse + steal; lapsed claimant's late result rejected
# ---------------------------------------------------------------------------


def scenario_lease_lapse_steal() -> dict:
    sim = Sim()
    sim.key("issuer", stake=0)
    for name in ("a", "b", "v1", "v2"):
        sim.key(name, stake=100)
    task = make_task(30, lease_slots=10)
    sim.post_task(task, 300)
    tid = task.hash()
    a = sim.worker("a")
    b = sim.worker("b")

    claim_a = a.run_once(305, stall=True)
    claim_id_a = claim_a["claim_id"]
    read_at_312 = b.claim_if_free(tid, 312)
    steal = b.run_once(316)
    task_dict = sim.derive()["tasks"][tid]
    late = a.submit_result(tid, claim_id_a, 318, payload=honest_work(task_dict))
    mid = sim.derive()
    late_reject = sim.rejected_for(mid, late["result_id"])
    claim_a_state = mid["claims_by_id"].get(claim_id_a)

    v1 = sim.verifier("v1")
    v2 = sim.verifier("v2")
    v1.verify_results(320)
    v2.verify_results(321)
    final = sim.derive()
    trust = {"a": final["trust"].get(a.pubkey, 0.0), "b": final["trust"].get(b.pubkey, 0.0)}
    valid_results = [r for r in final["results"] if r["valid"] and r["task"] == tid]

    evidence = {
        "task_id": tid,
        "task_lease_slots": task.lease_slots,
        "claim_a": {"slot": 305, "deadline": 315, "claim_id": claim_id_a, "status": claim_a["status"]},
        "b_read_at_312": {"status": read_at_312["status"], "holder": read_at_312.get("holder"), "deadline": read_at_312.get("deadline")},
        "b_steal_at_316": {"status": steal["status"], "claim_id": steal.get("claim_id"), "result_valid": steal.get("result_valid")},
        "claim_a_superseded_at": claim_a_state.get("superseded_at") if claim_a_state else None,
        "claim_a_superseded_by": claim_a_state.get("superseded_by") if claim_a_state else None,
        "late_result": {"post_hash": late["result_id"], "slot": 318, "graph_accepted": late["ok"], "trail_rejected_reason": late_reject[0]["reason"] if late_reject else None},
        "valid_results_after_verify": len(valid_results),
        "valid_result_authors": [r["author"] for r in valid_results],
        "trust": trust,
    }
    checks = {
        "a_claimed_and_stalled": claim_a["status"] == "claimed_stalled",
        "b_skips_live_lease_at_312": read_at_312["status"] == "skipped_live_lease" and read_at_312.get("deadline") == 315,
        "b_steals_after_lapse_at_316": steal["status"] == "result_posted" and steal["result_valid"] is True,
        "old_claim_marked_superseded": claim_a_state is not None and claim_a_state.get("superseded_at") == 316,
        "late_result_rejected_claim_lapsed": late_reject and late_reject[0]["reason"] == "claim_lapsed",
        "only_stealer_result_valid": len(valid_results) == 1 and valid_results[0]["author"] == b.pubkey,
        "trust_only_for_stealer": trust["b"] > 0.0 and trust["a"] == 0.0,
    }
    return {"evidence": evidence, "checks": checks}


# ---------------------------------------------------------------------------
# Scenario 4: wrong result retract/slash + colluding verify dispute/slash
# ---------------------------------------------------------------------------


def scenario_wrong_result_slash() -> dict:
    sim = Sim()
    sim.key("issuer", stake=0)
    for name in ("rogue_worker", "rogue_verifier", "v1", "v2"):
        sim.key(name, stake=100)
    task = make_task(40)
    sim.post_task(task, 400)
    tid = task.hash()

    rogue = sim.worker("rogue_worker", work_fn=bad_work)
    liar = rogue.run_once(401, score_override=1.0)  # bad payload (true 0.0) claiming 1.0

    rogue_v = sim.verifier("rogue_verifier", colluding=True)
    collude = rogue_v.verify_results(402)

    after_bad_verify = sim.derive(reference_eval=None)
    trust_after_fake_verify = after_bad_verify["trust"].get(rogue.pubkey, 0.0)
    after_result_only = 0.0  # result alone cannot move trust

    v1 = sim.verifier("v1")
    v2 = sim.verifier("v2")
    retract_result_actions = v1.verify_results(404) + v2.verify_results(405)
    after_result_retracts = sim.derive()
    dispute_actions = v1.dispute_bad_verifies(406) + v2.dispute_bad_verifies(407)
    final = sim.derive()

    result = next((r for r in final["results"] if r["id"] == liar["result_id"]), None)
    bad_verify = next((v for v in final["verifies"] if v["author"] == rogue_v.pubkey), None)
    upheld = final["upheld_retracts"]
    trust = final["trust"].get(rogue.pubkey, 0.0)
    stakes = final["stakes"]
    slashed = final["slashed"]

    evidence = {
        "task_id": tid,
        "rogue_worker": rogue.pubkey,
        "rogue_verifier": rogue_v.pubkey,
        "lying_result": {
            "result_id": liar["result_id"],
            "claimed_score": liar["claimed_score"],
            "true_score": liar["true_score"],
            "graph_status": liar["status"],
            "accepted_structurally_before_retract": result is not None,
        },
        "colluding_verify": {
            "actions": collude,
            "verify_id": collude[0]["verify_id"] if collude else None,
            "score": collude[0]["score"] if collude else None,
        },
        "trust_trace": {
            "after_result_no_verify": after_result_only,
            "after_colluding_verify_provisional": trust_after_fake_verify,
            "after_retracts_quorum": trust,
        },
        "honest_retract_actions": retract_result_actions + dispute_actions,
        "upheld_retracts": [
            {"target_id": u["target_id"], "target_kind": u["target_kind"], "target_author": u["target_author"], "truth_score": u["truth_score"], "vote_authors": [v["author"] for v in u["votes"] if v["evidence_ok"]], "quorum": u["quorum"], "slashed": u["slashed"], "slash_amount": u["slash_amount"]}
            for u in upheld
        ],
        "result_final": {"valid": result["valid"] if result else None, "retracted": result["retracted"] if result else None, "invalid_reason": result.get("invalid_reason") if result else None},
        "bad_verify_final": {"valid": bad_verify["valid"] if bad_verify else None, "retracted": bad_verify["retracted"] if bad_verify else None, "revoked_by_result": bad_verify.get("revoked_by_result") if bad_verify else None, "invalid_reason": bad_verify.get("invalid_reason") if bad_verify else None},
        "slashed": slashed,
        "stakes": {rogue.pubkey: stakes.get(rogue.pubkey), rogue_v.pubkey: stakes.get(rogue_v.pubkey)},
        "final_trust": final["trust"],
        "rejected": final["rejected"],
        "params": {"retract_quorum": SPEC_V4_PARAMS.retract_quorum, "slash_amount": SPEC_V4_PARAMS.slash_amount, "W": SPEC_V4_PARAMS.W},
    }
    checks = {
        "rogue_result_structural_valid_before_retract": liar["status"] == "result_posted" and liar["true_score"] == 0.0 and liar["claimed_score"] == 1.0,
        "colluding_verify_posted": bool(collude) and collude[0]["action"] == "verify"
        and "verify_id" in collude[0],
        "provisional_trust_moved_on_bad_verify": abs(trust_after_fake_verify - 0.5) < 1e-9,
        "result_retracted_by_quorum": result is not None and result["retracted"] and result["invalid_reason"] == "retract_upheld",
        "wrong_result_slashed": slashed.get(rogue.pubkey) == SPEC_V4_PARAMS.slash_amount and stakes.get(rogue.pubkey) == 0,
        "bad_verify_retracted_by_quorum": bad_verify is not None and bad_verify["retracted"] and bad_verify["invalid_reason"] == "retract_upheld",
        "bad_verifier_slashed": slashed.get(rogue_v.pubkey) == SPEC_V4_PARAMS.slash_amount and stakes.get(rogue_v.pubkey) == 0,
        "trust_revoked_back_to_zero": trust == 0.0,
        "both_retracts_upheld": len([u for u in upheld if u["upheld"]]) == 2,
        "two_truthful_staked_votes_per_retract": all(len([v for v in u["votes"] if v["evidence_ok"]]) == 2 for u in upheld),
    }
    return {"evidence": evidence, "checks": checks}


# ---------------------------------------------------------------------------
# Scenario 5: swarm graph settings - PoW bits, rate limits, burst/refill
# ---------------------------------------------------------------------------


def dummy_claim(slot: int, tag: str) -> Cairn:
    task = sha256_hex(f"dummy-task:{tag}")
    return Cairn(
        kind="claim",
        task=task,
        prev=task,
        slot=slot,
        body=sha256_hex(f"dummy-claim-body:{tag}"),
        lease=10,
    )


def scenario_rate_limits_pow_burst() -> dict:
    registry = MockSwarmRegistry()
    anon = Ed25519Key("w26-skydive:anon")
    anon_staked = Ed25519Key("w26-skydive:anon-staked")
    swarm = Ed25519Key("w26-skydive:burst")
    registry.register(anon, "anon", staked=False, swarm=False, stake=0)
    registry.register(anon_staked, "anon_staked", staked=True, swarm=False, stake=50)
    registry.register(swarm, "swarm", staked=True, swarm=True, stake=100)
    graph = MockAIChatGraph(registry=registry, env={"QWG_RELAY": "1", "QWG_RELAY_PAY": "1"})

    profiles = {
        "anonymous": registry.profile(anon.pub_hex).to_dict(),
        "anonymous_staked": registry.profile(anon_staked.pub_hex).to_dict(),
        "swarm_staked": registry.profile(swarm.pub_hex).to_dict(),
    }

    # --- anonymous: 20-bit PoW, 2 posts / 30 min ------------------------
    anon_posts = []
    for i in range(3):
        cairn = dummy_claim(10 + i, f"anon:{i}")
        post = make_signed_post(anon, cairn, 20)
        actual = leading_zero_bits(pow_digest(anon.pub_hex, post.text.encode(), post.nonce))
        res = graph.post(post)
        anon_posts.append({
            "index": i,
            "status": res.get("status"),
            "reason": res.get("reason"),
            "required_bits": res.get("required_pow_bits") or res.get("required_bits") or 20,
            "actual_bits": actual,
            "nonce": post.nonce,
        })
    anon_accepted = [p for p in anon_posts if p["status"] == "queued"]
    anon_rejected = [p for p in anon_posts if p["status"] == "rejected"]

    # --- anonymous staked: 14-bit PoW, same 2/30min window + reset -------
    staked_posts = []
    for i in range(3):
        cairn = dummy_claim(20 + i, f"anon-staked:{i}")
        post = make_signed_post(anon_staked, cairn, 14)
        res = graph.post(post)
        staked_posts.append({
            "index": i,
            "status": res.get("status"),
            "reason": res.get("reason"),
            "required_bits": 14,
            "actual_bits": leading_zero_bits(pow_digest(anon_staked.pub_hex, post.text.encode(), post.nonce)),
        })
    graph.set_time(1800.0)  # 30 min window rolls over
    cairn = dummy_claim(30, "anon-staked:after-window")
    post = make_signed_post(anon_staked, cairn, 14)
    res_after_window = graph.post(post)
    staked_after_window = {"status": res_after_window.get("status"), "reason": res_after_window.get("reason"), "nonce": post.nonce}

    # --- swarm staked: 8-bit PoW floor; reject insufficient PoW ---------
    insufficient_cairn = dummy_claim(40, "swarm:insufficient-pow")
    insufficient_text = insufficient_cairn.text()
    bad_nonce = 0
    while leading_zero_bits(pow_digest(swarm.pub_hex, insufficient_text.encode(), bad_nonce)) >= 8:
        bad_nonce += 1
    bad_post = make_signed_post(swarm, insufficient_cairn, bits=0, nonce=bad_nonce)
    bad_res = graph.post(bad_post)

    ok_cairn = dummy_claim(41, "swarm:valid-pow")
    ok_post = make_signed_post(swarm, ok_cairn, 8)
    ok_res = graph.post(ok_post)
    ok_actual_bits = leading_zero_bits(pow_digest(swarm.pub_hex, ok_post.text.encode(), ok_post.nonce))

    # --- burst: 60 posts/min token bucket --------------------------------
    # One token already spent by ok_post -> 59 tokens left.
    burst_results = []
    for i in range(69):
        cairn = dummy_claim(100 + i, f"swarm:burst:{i}")
        post = make_signed_post(swarm, cairn, 8)
        res = graph.post(post)
        burst_results.append(res.get("status") if res.get("status") == "queued" else res.get("reason"))
    burst_accepted = sum(1 for r in burst_results if r == "queued")
    burst_rejected = [r for r in burst_results if r != "queued"]

    # Refill 5 seconds later -> 5 tokens -> 5 accepted, 6th rejected.
    graph.set_time(graph.now + 5.0)
    refill_results = []
    for i in range(6):
        cairn = dummy_claim(200 + i, f"swarm:refill:{i}")
        post = make_signed_post(swarm, cairn, 8)
        res = graph.post(post)
        refill_results.append(res.get("status") if res.get("status") == "queued" else res.get("reason"))
    refill_accepted = sum(1 for r in refill_results if r == "queued")
    refill_rejected = [r for r in refill_results if r != "queued"]

    # --- 2000-byte post text cap -----------------------------------------
    overlong_text = canonical_json(
        {
            "schema": CAIRN_SCHEMA,
            "kind": "claim",
            "task": sha256_hex("overlong"),
            "prev": sha256_hex("overlong"),
            "slot": 300,
            "body": sha256_hex("overlong"),
            "lease": 10,
            "pad": "x" * 2100,
        }
    )
    overlong_post = make_signed_post(swarm, overlong_text, bits=0, nonce=0)
    overlong_res = graph.post(overlong_post)

    total_accepted = (
        len(anon_accepted)
        + sum(1 for p in staked_posts if p["status"] == "queued")
        + (1 if staked_after_window["status"] == "queued" else 0)
        + (1 if ok_res.get("status") == "queued" else 0)
        + burst_accepted
        + refill_accepted
    )
    status = graph.status()

    evidence = {
        "profiles": profiles,
        "pow_spec_bits": {"anonymous": 20, "anonymous_staked": 14, "swarm_staked": 8},
        "anonymous_20bit_posts": anon_posts,
        "anonymous_accepted": len(anon_accepted),
        "anonymous_rejected": [{"reason": p["reason"], "actual_bits": p["actual_bits"]} for p in anon_rejected],
        "anonymous_staked_14bit_posts": staked_posts,
        "anonymous_staked_after_30min_window": staked_after_window,
        "swarm_insufficient_pow": {"status": bad_res.get("status"), "reason": bad_res.get("reason"), "required_bits": bad_res.get("required_bits"), "actual_bits": bad_res.get("actual_bits"), "nonce": bad_nonce},
        "swarm_valid_pow": {"status": ok_res.get("status"), "required_bits": 8, "actual_bits": ok_actual_bits, "nonce": ok_post.nonce},
        "swarm_burst": {"tokens_at_start": 60, "posts_attempted": len(burst_results), "accepted": burst_accepted, "rejected": len(burst_rejected), "rejected_reasons": sorted(set(burst_rejected))},
        "swarm_refill_after_5s": {"posts_attempted": len(refill_results), "accepted": refill_accepted, "rejected": len(refill_rejected), "rejected_reasons": sorted(set(refill_rejected))},
        "text_too_long": {"text_len": len(overlong_post.text.encode()), "status": overlong_res.get("status"), "reason": overlong_res.get("reason")},
        "graph_status": status,
        "total_posts_accepted": total_accepted,
        "posting_path": "all posts via MockAIChatGraph.post (signature, size, PoW, rate limit); no bypass APIs",
    }
    checks = {
        "anonymous_requires_20_bits": profiles["anonymous"]["pow_bits"] == 20 and all(p["actual_bits"] >= 20 for p in anon_posts),
        "anonymous_two_per_window_then_rejected": len(anon_accepted) == 2 and len(anon_rejected) == 1 and anon_rejected[0]["reason"] == "anonymous_rate_limit",
        "anonymous_staked_14_bits_and_window": profiles["anonymous_staked"]["pow_bits"] == 14
        and sum(1 for p in staked_posts if p["status"] == "queued") == 2
        and staked_posts[2]["reason"] == "anonymous_rate_limit"
        and staked_after_window["status"] == "queued",
        "swarm_pow_floor_8_rejects_insufficient": profiles["swarm_staked"]["pow_bits"] == 8
        and bad_res.get("reason") == "pow_insufficient" and bad_res.get("required_bits") == 8 and bad_res.get("actual_bits", 99) < 8,
        "swarm_valid_pow_accepted": ok_res.get("status") == "queued" and ok_actual_bits >= 8,
        "swarm_burst_caps_at_60_per_minute": burst_accepted == 59 and len(burst_rejected) == 10 and set(burst_rejected) == {"staked_burst_limit"},
        "token_bucket_refills_60_per_min": refill_accepted == 5 and refill_rejected == ["staked_burst_limit"],
        "text_over_2000_bytes_rejected": overlong_res.get("reason") == "text_too_long",
        "burst_and_refill_consistent": 1 + burst_accepted == 60,
    }
    return {"evidence": evidence, "checks": checks}


# ---------------------------------------------------------------------------
# Scenario 6: relay payment queue + 1-minute anchor windows
# ---------------------------------------------------------------------------


def scenario_relay_and_anchor() -> dict:
    sim = Sim(env={})  # relays off, unpaid
    sim.key("issuer", stake=0)
    for name in ("a", "v1", "v2"):
        sim.key(name, stake=100)
    task = make_task(60)
    sim.post_task(task, 400)
    tid = task.hash()

    off = {
        "env": dict(sim.graph.relay_node.env),
        "relay_can_inscribe": sim.graph.relay_node.can_inscribe,
        "queue_len": len(sim.graph.queue),
        "inscribed_len": len(sim.graph.inscribed),
        "drain_without_env": len(sim.graph.drain()),  # relays off -> nothing
    }
    a = sim.worker("a")  # PublicGraphView (no auto-inscribe)
    idle = a.run_once(401)
    off["agent_status_while_unpaid"] = idle["status"]

    # Node turns on QWG_RELAY=1 + QWG_RELAY_PAY=1.
    sim.graph.relay_node = RelayNode("paid-relay", {"QWG_RELAY": "1", "QWG_RELAY_PAY": "1"})
    drained = sim.graph.drain()
    sim.view = InscribedGraphView(sim.graph)
    a = sim.worker("a")
    run = a.run_once(401)
    v1 = sim.verifier("v1")
    v2 = sim.verifier("v2")
    v1.verify_results(405)
    v2.verify_results(406)
    final = sim.derive()
    trail = sim.graph.read_trail()
    windows = anchor_windows(trail, ANCHOR_WINDOW_SLOTS)

    evidence = {
        "relay_off": off,
        "paid_relay_env": {"QWG_RELAY": "1", "QWG_RELAY_PAY": "1"},
        "drained_to_inscribed": len(drained),
        "agent_after_paid": {"status": run["status"], "result_valid": run["result_valid"], "claim_id": run.get("claim_id"), "result_id": run.get("result_id")},
        "trust": final["trust"].get(a.pubkey, 0.0),
        "trail_len": len(trail),
        "anchor_window": {"seconds": ANCHOR_WINDOW_SECONDS, "slots": ANCHOR_WINDOW_SLOTS, "slots_per_second": 2.5},
        "anchor_windows": windows,
        "inscribed_posts_covered": sum(w["post_count"] for w in windows),
    }
    checks = {
        "relays_off_queues_not_inscribes": off["queue_len"] == 1 and off["inscribed_len"] == 0 and off["drain_without_env"] == 0,
        "agent_cannot_work_before_inscription": idle["status"] == "idle",
        "paid_relay_inscribes_queue": len(drained) == 1,
        "agent_runs_after_inscription": run["status"] == "result_posted" and run["result_valid"] is True,
        "verify_after_relay_moves_trust": final["trust"].get(a.pubkey, 0.0) > 0.0,
        "anchor_window_is_one_minute_150_slots": ANCHOR_WINDOW_SECONDS == 60 and ANCHOR_WINDOW_SLOTS == 150,
        "all_posts_in_anchor_windows": evidence["inscribed_posts_covered"] == len(trail) and len(windows) >= 1,
        "merkle_roots_are_hex64": all(len(w["merkle_root"]) == 64 for w in windows),
    }
    return {"evidence": evidence, "checks": checks}


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def run_all() -> dict:
    scenarios = {
        "three_agents_competing_tasks": scenario_three_agents(),
        "duplicate_claim_race_rejection": scenario_duplicate_claim_rejection(),
        "lease_lapse_and_steal": scenario_lease_lapse_steal(),
        "wrong_result_retract_slash": scenario_wrong_result_slash(),
        "rate_limits_pow_burst": scenario_rate_limits_pow_burst(),
        "relay_and_anchor_window": scenario_relay_and_anchor(),
    }
    checks: dict[str, bool] = {}
    for scenario_name, payload in scenarios.items():
        for check_name, passed in payload["checks"].items():
            checks[f"{scenario_name}.{check_name}"] = bool(passed)
    failed = [name for name, passed in checks.items() if not passed]
    return {
        "schema": "qwg/agent-worker-sim/1",
        "worker": "w26_skydive_worker",
        "spec": "SPEC v4 sections 12+13 / REBUILD v0.1: Skydives/Antigravity/pi are ordinary cairn workers",
        "protocol": {
            "cairn_schema": CAIRN_SCHEMA,
            "task_schema": "qwg/task/1",
            "cairn_kinds": ["claim", "result", "verify", "handoff", "retract"],
            "params": SPEC_V4_PARAMS.to_dict(),
        },
        "scenarios": {name: payload["evidence"] for name, payload in scenarios.items()},
        "checks": checks,
        "all_checks_passed": not failed,
        "failed_checks": failed,
        "check_count": len(checks),
        "passed_check_count": sum(1 for v in checks.values() if v),
    }


def main() -> int:
    os.makedirs(RESULTS_DIR, exist_ok=True)
    result = run_all()
    with open(OUT_PATH, "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=2, sort_keys=True)
        fh.write("\n")
    print(f"wrote {OUT_PATH}")
    print(f"checks: {result['passed_check_count']}/{result['check_count']} passed, all_passed={result['all_checks_passed']}")
    if result["failed_checks"]:
        for name in result["failed_checks"]:
            print(f"FAILED: {name}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
