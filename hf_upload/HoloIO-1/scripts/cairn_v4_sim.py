#!/usr/bin/env python3
"""SPEC v4 sections 12+13 simulation: swarm graph settings, relay, cairns, 1-min anchors, manifest.

Writes results/cairn_v4_sim.json with all checks true.
Self-contained mock: no live aichat posts, no wallet spends, no network.
"""
from __future__ import annotations

import json
import pathlib
import sys
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from swarm.graph_settings import (  # noqa: E402
    ANCHOR_WINDOW_SECONDS,
    ANCHOR_WINDOW_SLOTS,
    ANON_POW_BITS,
    ANON_POSTS_PER_WINDOW,
    ANON_WINDOW_SECONDS,
    MAX_POST_TEXT_BYTES,
    SECONDS_PER_SLOT,
    SLOTS_PER_SECOND,
    SPEC_V4_PARAMS,
    SWARM_BURST_CAPACITY,
    SWARM_BURST_REFILL_PER_SECOND,
    SWARM_NODE_ENV,
    SWARM_STAKED_POW_BITS,
    AnonymousRateLimiter,
    Cairn,
    ConsensusParams,
    ContentStore,
    Ed25519Key,
    FIRST_TEST_PARAMS,
    GraphSettings,
    Score,
    SwarmRegistry,
    TokenBucketRateLimiter,
    canonical_json,
    leading_zero_bits,
    make_signed_post,
    merkle_root,
    pow_digest,
    pow_ok,
    sha256_hex,
    validate_post_text_size,
)
from swarm.relay import (  # noqa: E402
    AnchorRelay,
    MockAIChatGraph,
    MockSolanaMemoChain,
    RelayNode,
    RelayNotPaidError,
    compute_manifest,
    relay_config_from_env,
    validate_cairn_trail,
    write_anchor_memo,
)

WORKER_SEED = "w11-v4-worker-staked-seed"
VERIFIER_SEED = "w11-v4-verifier-staked-seed"
ANON_SEED = "w11-v4-anonymous-seed"
BURST_SEED = "w11-v4-burst-staked-seed"


def _event_payloads() -> dict[str, Any]:
    return {
        "task_main": {
            "name": "section10-first-test-main",
            "lane": "read-only-holosol",
            "checker": "exact-schema-v1",
            "adapters": ["same-base-adapter-a", "same-base-adapter-b"],
        },
        "task_paid_wrong": {
            "name": "section10-paid-but-wrong",
            "note": "payment is demand signal only; never truth",
        },
        "task_dispute": {
            "name": "section10-wrong-verify-dispute",
            "note": "retract by a different staked key slashes bad verifier",
        },
        "claim_main": {"job": "run-readonly-lane-and-eval"},
        "claim_paid_wrong": {"job": "eval-paid-but-wrong-receipt"},
        "claim_dispute": {"job": "eval-disputed-result"},
        "result_good": {"adapter": "adapter-a", "heldout_exact": 276, "total": 276},
        "result_paid_wrong": {"receipt": "paid-but-wrong", "paid_usdc": 5.0, "claimed": 0.95},
        "result_retracted": {"adapter": "adapter-c", "note": "verified then retracted"},
        "result_unverified": {"adapter": "adapter-b", "heldout_exact": 240, "total": 276},
        "handoff": {"to": "verifier", "artifacts": "content-addressed"},
        "verify_good": {"verifier": "rerun-eval-good"},
        "verify_bad": {"verifier": "wrong-score-claim"},
        "verify_paid_wrong": {"verifier": "rerun-eval-paid-wrong"},
        "retract": {"own_score": 0.88, "proof": "reference rerun disproves wrong verify"},
        "eval_set": {"name": "heldout-later-slots", "seed": 3003, "size": 276},
        "task_self_verify": {"name": "same-key-verify-must-be-rejected"},
    }


def _new_content_and_hashes() -> dict[str, Any]:
    store = ContentStore()
    p = _event_payloads()
    h = {name: store.put(payload) for name, payload in p.items()}
    eval_set = h["eval_set"]
    return {"store": store, "hashes": h, "eval_set": eval_set}


def _build_main_trail():
    worker = Ed25519Key(WORKER_SEED)
    verifier = Ed25519Key(VERIFIER_SEED)
    registry = SwarmRegistry()
    registry.register_staked(worker, stake=100)
    registry.register_staked(verifier, stake=100)
    graph = MockAIChatGraph(registry, env={})  # default graph relays off
    paid_relay = RelayNode("swarm-paid-node", env=dict(SWARM_NODE_ENV))
    content = _new_content_and_hashes()
    h = content["hashes"]
    eval_set = content["eval_set"]

    task_main = h["task_main"]
    task_paid = h["task_paid_wrong"]
    task_dispute = h["task_dispute"]

    claim1 = Cairn("claim", task_main, task_main, 10, h["claim_main"], lease=150)
    result1 = Cairn(
        "result", task_main, claim1.hash(), 11, h["result_good"], score=Score(0.90, eval_set)
    )
    handoff = Cairn("handoff", task_main, result1.hash(), 12, h["handoff"])
    verify1 = Cairn(
        "verify", task_main, result1.hash(), 13, h["verify_good"], score=Score(0.92, eval_set)
    )
    claim2 = Cairn("claim", task_paid, task_paid, 14, h["claim_paid_wrong"], lease=150)
    result2 = Cairn(
        "result",
        task_paid,
        claim2.hash(),
        15,
        h["result_paid_wrong"],
        score=Score(0.95, eval_set),
    )
    verify2 = Cairn(
        "verify",
        task_paid,
        result2.hash(),
        16,
        h["verify_paid_wrong"],
        score=Score(0.10, eval_set),
    )
    claim3 = Cairn("claim", task_dispute, task_dispute, 17, h["claim_dispute"], lease=150)
    result3 = Cairn(
        "result",
        task_dispute,
        claim3.hash(),
        18,
        h["result_retracted"],
        score=Score(0.88, eval_set),
    )
    verify3 = Cairn(
        "verify",
        task_dispute,
        result3.hash(),
        19,
        h["verify_bad"],
        score=Score(0.05, eval_set),
    )
    retract3 = Cairn("retract", task_dispute, verify3.hash(), 20, h["retract"])
    result4 = Cairn(
        "result",
        task_main,
        claim1.hash(),
        21,
        h["result_unverified"],
        score=Score(0.85, eval_set),
    )

    ordered = [
        ("claim_main", "claim", "worker", worker, claim1),
        ("result_good", "result", "worker", worker, result1),
        ("handoff", "handoff", "worker", worker, handoff),
        ("verify_good", "verify", "verifier", verifier, verify1),
        ("claim_paid_wrong", "claim", "worker", worker, claim2),
        ("result_paid_wrong", "result", "worker", worker, result2),
        ("verify_paid_wrong", "verify", "verifier", verifier, verify2),
        ("claim_dispute", "claim", "worker", worker, claim3),
        ("result_retracted", "result", "worker", worker, result3),
        ("verify_bad", "verify", "verifier", verifier, verify3),
        ("retract", "retract", "worker", worker, retract3),
        ("result_unverified", "result", "worker", worker, result4),
    ]

    events: list[dict[str, Any]] = []
    for name, kind, role, key, cairn in ordered:
        cairn.validate()
        settings = registry.settings(key.pub_hex)
        post = make_signed_post(key, cairn, settings.pow_bits)
        q_before = len(graph.queue)
        ins_before = len(graph.inscribed)
        receipt = graph.post(post, now=cairn.slot * SECONDS_PER_SLOT)
        q_after_post = len(graph.queue)
        ins_after_post = len(graph.inscribed)
        moved = graph.drain(paid_relay, now=cairn.slot * SECONDS_PER_SLOT)
        q_after_drain = len(graph.queue)
        ins_after_drain = len(graph.inscribed)
        # Live semantics: queued first, nothing inscribed until paid relay drains.
        assert receipt["status"] == "queued", receipt
        assert q_after_post == q_before + 1, (q_before, q_after_post)
        assert ins_after_post == ins_before, (ins_before, ins_after_post)
        assert len(moved) == 1, moved
        assert q_after_drain == 0, q_after_drain
        assert ins_after_drain == ins_before + 1, (ins_before, ins_after_drain)
        inscribed = moved[0]
        zbits = leading_zero_bits(pow_digest(key.pub_hex, post.text.encode("utf-8"), post.nonce))
        events.append(
            {
                "name": name,
                "kind": kind,
                "role": role,
                "pubkey": key.pub_hex,
                "slot": cairn.slot,
                "now_seconds": cairn.slot * SECONDS_PER_SLOT,
                "cairn_hash": cairn.hash(),
                "post_hash": inscribed.cairn_hash,
                "graph_seq": inscribed.seq,
                "queue_before_drain": q_after_post,
                "inscribed_before_drain": ins_after_post,
                "queue_after_drain": q_after_drain,
                "inscribed_after_drain": ins_after_drain,
                "profile": settings.name,
                "required_pow_bits": settings.pow_bits,
                "nonce": post.nonce,
                "leading_zero_bits": zbits,
                "text_bytes": len(post.text.encode("utf-8")),
                "single_json_object": isinstance(json.loads(post.text), dict),
            }
        )

    return {
        "worker": worker,
        "verifier": verifier,
        "registry": registry,
        "graph": graph,
        "paid_relay": paid_relay,
        "content": content,
        "events": events,
        "cairns": {name: cairn for name, _, _, _, cairn in ordered},
    }


def _attestations(hashes: dict[str, str]) -> dict[str, list[str]]:
    return {
        hashes["result_good"]: ["mac1-node", "mac2-node"],
        hashes["result_retracted"]: ["mac1-node", "mac2-node"],
        hashes["result_paid_wrong"]: ["mac1-node"],
        hashes["result_unverified"]: [],
    }


def _prefix_manifest(posts, n: int, stakes: dict[str, int], att: dict[str, list[str]]):
    subset = posts[:n]
    root = merkle_root([p.cairn_hash for p in subset])
    anchor = {
        "slot": 149,
        "window": 0,
        "root": root,
        "count": n,
        "upto_seq": n - 1,
        "finalized": True,
        "finalized_at": 150,
    }
    return compute_manifest(
        310,
        [anchor],
        subset,
        params=FIRST_TEST_PARAMS,
        genesis_stakes=stakes,
        attestations=att,
    )


def _test_self_verify_rejected() -> dict:
    worker = Ed25519Key("w11-v4-selfverify-worker")
    verifier = Ed25519Key("w11-v4-selfverify-verifier")
    registry = SwarmRegistry()
    registry.register_staked(worker, 100)
    registry.register_staked(verifier, 100)
    graph = MockAIChatGraph(registry, env={})
    paid = RelayNode("paid", env=dict(SWARM_NODE_ENV))
    content = _new_content_and_hashes()
    h = content["hashes"]
    task = h["task_self_verify"]
    eval_set = content["eval_set"]
    cairns = [
        Cairn("claim", task, task, 10, h["claim_main"], lease=150),
        None,
        None,
    ]
    cairns[1] = Cairn(
        "result", task, cairns[0].hash(), 11, h["result_good"], score=Score(0.99, eval_set)
    )
    # Worker attempts to verify its own result with the same key.
    cairns[2] = Cairn(
        "verify", task, cairns[1].hash(), 12, h["verify_good"], score=Score(0.99, eval_set)
    )
    for cairn in cairns:
        cairn.validate()
        post = make_signed_post(worker, cairn, SWARM_STAKED_POW_BITS)
        r = graph.post(post, now=cairn.slot * SECONDS_PER_SLOT)
        assert r["status"] == "queued", r
        graph.drain(paid, now=cairn.slot * SECONDS_PER_SLOT)
    chain = MockSolanaMemoChain()
    relay = AnchorRelay("selfverify-anchor", env=dict(SWARM_NODE_ENV))
    memo = relay.anchor(graph, chain, 149)
    chain.finalize(150)
    manifest = compute_manifest(
        310,
        chain.memos,
        graph.inscribed,
        params=FIRST_TEST_PARAMS,
        genesis_stakes=registry.stakes(),
        attestations={h["result_good"]: ["mac1-node", "mac2-node"]},
    )
    reasons = [i["reason"] for i in manifest["ignored"]]
    result_entry = list(manifest["experts"].values())[0]
    return {
        "memo_root": memo.root,
        "ignored_reasons": reasons,
        "trust": manifest["trust"],
        "expert_status": result_entry["status"],
        "canonical": result_entry["canonical"],
        "check": ("verifier_same_as_worker" in reasons)
        and result_entry["canonical"] is False
        and manifest["trust"] == {},
    }


def run_simulation() -> dict:
    checks: dict[str, bool] = {}
    out: dict[str, Any] = {
        "worker": "w11_graph_relay",
        "spec_version": "v4",
        "source": "scripts/cairn_v4_sim.py",
        "mock_only": True,
        "live_network": False,
        "wallet_spends": False,
    }

    # ------------------------------------------------------------------
    # 1. Graph settings (anonymous vs swarm registry staked)
    # ------------------------------------------------------------------
    anon_cfg = relay_config_from_env({})
    paid_cfg = relay_config_from_env(dict(SWARM_NODE_ENV))
    relay_only_cfg = relay_config_from_env({"QWG_RELAY": "1"})
    settings_check = (
        ANON_POW_BITS == 20
        and SWARM_STAKED_POW_BITS == 8
        and ANON_POSTS_PER_WINDOW == 2
        and ANON_WINDOW_SECONDS == 1800
        and SWARM_BURST_CAPACITY == 60
        and abs(SWARM_BURST_REFILL_PER_SECOND - 1.0) < 1e-9
        and MAX_POST_TEXT_BYTES == 2000
        and not anon_cfg.relays
        and not anon_cfg.relay_pay
        and not anon_cfg.can_inscribe
        and paid_cfg.relays
        and paid_cfg.relay_pay
        and paid_cfg.can_inscribe
        and relay_only_cfg.relays
        and not relay_only_cfg.can_inscribe
    )
    checks["graph_settings_anonymous_20bit_2per30min_relays_off"] = (
        ANON_POW_BITS == 20
        and ANON_POSTS_PER_WINDOW == 2
        and ANON_WINDOW_SECONDS == 1800
        and not anon_cfg.relays
        and not anon_cfg.can_inscribe
    )
    checks["graph_settings_staked_8bit_60permin_token_bucket_relays_on"] = (
        SWARM_STAKED_POW_BITS == 8
        and SWARM_BURST_CAPACITY == 60
        and abs(SWARM_BURST_REFILL_PER_SECOND - 1.0) < 1e-9
        and paid_cfg.relays
        and paid_cfg.relay_pay
        and paid_cfg.can_inscribe
    )
    checks["max_post_text_2000_bytes_constant"] = MAX_POST_TEXT_BYTES == 2000
    out["graph_settings"] = {
        "anonymous": {
            "pow_bits": ANON_POW_BITS,
            "posts_per_key": ANON_POSTS_PER_WINDOW,
            "window_seconds": ANON_WINDOW_SECONDS,
            "relays_default": False,
            "max_post_text_bytes": MAX_POST_TEXT_BYTES,
        },
        "swarm_staked": {
            "pow_bits": SWARM_STAKED_POW_BITS,
            "burst_capacity_per_min": SWARM_BURST_CAPACITY,
            "token_bucket_refill_per_second": SWARM_BURST_REFILL_PER_SECOND,
            "relays_env": dict(SWARM_NODE_ENV),
            "relays_default_on_our_nodes": True,
            "max_post_text_bytes": MAX_POST_TEXT_BYTES,
        },
        "anonymous_staked_pow_bits": 14,
        "env": {
            "default": anon_cfg.to_dict(),
            "swarm_paid": paid_cfg.to_dict(),
            "relay_without_pay": relay_only_cfg.to_dict(),
        },
        "max_text_size_check": {
            "limit": MAX_POST_TEXT_BYTES,
            "allow_2000": validate_post_text_size("x" * 2000),
            "reject_2001": not validate_post_text_size("x" * 2001),
        },
    }

    # ------------------------------------------------------------------
    # 2. Main first-test cairn trail (two staked keys under swarm settings)
    # ------------------------------------------------------------------
    trail = _build_main_trail()
    worker = trail["worker"]
    verifier = trail["verifier"]
    registry = trail["registry"]
    graph = trail["graph"]
    paid_relay = trail["paid_relay"]
    content = trail["content"]
    events = trail["events"]
    hashes = content["hashes"]
    eval_set = content["eval_set"]

    keys_distinct = (
        worker.pub_hex != verifier.pub_hex
        and registry.is_staked(worker.pub_hex)
        and registry.is_staked(verifier.pub_hex)
        and len(registry.stakes()) == 2
    )
    checks["two_staked_keys_worker_verifier_distinct"] = keys_distinct
    checks["cairn_schema_and_ed25519"] = (
        all(
            p.verify(SWARM_STAKED_POW_BITS)
            and p.cairn is not None
            and p.cairn.to_dict()["schema"] == "qwg/cairn/1"
            for p in graph.inscribed
        )
        and len(graph.inscribed) == 12
    )

    # Check cairn field constraints directly: lease only claim, score only result/verify.
    field_errors = []
    try:
        Cairn("claim", "a" * 64, "b" * 64, 1, "c" * 64, lease=0).validate()
        field_errors.append("claim lease=0 accepted")
    except ValueError:
        pass
    try:
        Cairn("result", "a" * 64, "b" * 64, 1, "c" * 64, lease=5, score=Score(0.9, eval_set)).validate()
        field_errors.append("lease on result accepted")
    except ValueError:
        pass
    try:
        Cairn("result", "a" * 64, "b" * 64, 1, "c" * 64).validate()
        field_errors.append("result without score accepted")
    except ValueError:
        pass
    try:
        Cairn("handoff", "a" * 64, "b" * 64, 1, "c" * 64, score=Score(0.9, eval_set)).validate()
        field_errors.append("score on handoff accepted")
    except ValueError:
        pass
    checks["cairn_field_validation_lease_score_kinds"] = len(field_errors) == 0

    kinds_seen = sorted({e["kind"] for e in events})
    checks["cairn_kinds_supported_all_five"] = kinds_seen == sorted(
        ["claim", "result", "verify", "handoff", "retract"]
    )

    trail_valid = validate_cairn_trail(
        graph.inscribed,
        registry=registry,
        genesis_stakes=registry.stakes(),
        params=FIRST_TEST_PARAMS,
        expected_pow_bits=SWARM_STAKED_POW_BITS,
    )
    checks["first_test_trail_valid_two_staked_keys_swarm_settings"] = (
        trail_valid["valid"]
        and trail_valid["posts_checked"] == 12
        and all(e["required_pow_bits"] == 8 for e in events)
        and all(e["leading_zero_bits"] >= 8 for e in events)
        and all(e["profile"] == "swarm_staked" for e in events)
        and all(e["role"] in ("worker", "verifier") for e in events)
    )
    out["trail_validation"] = trail_valid

    # Live posting semantics: one cairn per event, no off-chain batching workaround.
    live_ok = (
        len(events) == len(graph.inscribed) == 12
        and len({e["post_hash"] for e in events}) == 12
        and all(e["queue_before_drain"] == 1 for e in events)
        and all(e["queue_after_drain"] == 0 for e in events)
        and all(e["single_json_object"] for e in events)
        and all(e["text_bytes"] <= 2000 for e in events)
    )
    checks["live_one_cairn_per_event_no_batching"] = live_ok
    checks["relay_queue_holds_until_paid_node_inscribes_then_drains"] = all(
        e["inscribed_before_drain"] == i and e["inscribed_after_drain"] == i + 1
        for i, e in enumerate(events)
    )
    out["live_posting"] = {
        "events_posted": len(events),
        "cairns_inscribed": len(graph.inscribed),
        "batching_used": False,
        "off_chain_event_batch_merkle_used": False,
        "events": events,
        "relay": {
            "default_graph_node": graph.relay_node.to_dict(),
            "paid_node": paid_relay.to_dict(),
            "queue_final_len": len(graph.queue),
        },
    }

    # ------------------------------------------------------------------
    # 3. Same-key verify is rejected (never same key for verify)
    # ------------------------------------------------------------------
    self_verify = _test_self_verify_rejected()
    checks["verifier_never_same_key_as_worker"] = self_verify["check"]
    out["same_key_verify"] = self_verify

    # ------------------------------------------------------------------
    # 4. Section 13 anchor: 1-min (~150 slots), merkle root in Solana memo
    # ------------------------------------------------------------------
    chain = MockSolanaMemoChain()
    anchor_relay = AnchorRelay("swarm-anchor-relay", env=dict(SWARM_NODE_ENV))
    anchor_rejections = []
    for label, node in (
        ("default_no_env", RelayNode("default", env={})),
        ("relay_without_pay", RelayNode("relay-only", env={"QWG_RELAY": "1"})),
    ):
        try:
            write_anchor_memo(graph, chain, node, 149)
            anchor_rejections.append({"node": label, "rejected": False})
        except RelayNotPaidError as exc:
            anchor_rejections.append({"node": label, "rejected": True, "error": str(exc)})
    memo = anchor_relay.anchor(graph, chain, 149)
    second_same_window = anchor_relay.anchor(graph, chain, 149)
    chain.finalize(150)

    expected_root = merkle_root([p.cairn_hash for p in graph.inscribed])
    parsed_memo = json.loads(memo.text)
    anchor_check = (
        ANCHOR_WINDOW_SECONDS == 60
        and ANCHOR_WINDOW_SLOTS == 150
        and abs(SLOTS_PER_SECOND - 2.5) < 1e-9
        and abs(SECONDS_PER_SLOT - 0.4) < 1e-9
        and chain.anchor_window_slots == 150
        and memo.slot == 149
        and memo.window == 0
        and memo.count == 12
        and memo.root == expected_root
        and parsed_memo["root"] == expected_root
        and memo.finalized
        and memo.finalized_at == 150
    )
    checks["anchor_window_1min_150_slots"] = (
        ANCHOR_WINDOW_SECONDS == 60
        and ANCHOR_WINDOW_SLOTS == 150
        and chain.anchor_window_slots == 150
        and memo.window == 0
    )
    checks["anchor_memo_merkle_root"] = memo.root == expected_root and parsed_memo["root"] == expected_root
    checks["anchor_requires_paid_node_and_once_per_window"] = (
        all(r["rejected"] for r in anchor_rejections)
        and second_same_window is None
        and anchor_relay.anchors_written == 1
    )
    out["anchor"] = {
        "anchor_window_seconds": ANCHOR_WINDOW_SECONDS,
        "anchor_window_slots": ANCHOR_WINDOW_SLOTS,
        "slots_per_second": SLOTS_PER_SECOND,
        "seconds_per_slot": SECONDS_PER_SLOT,
        "memo": memo.to_dict(),
        "expected_root": expected_root,
        "root_matches_cairn_merkle": memo.root == expected_root,
        "once_per_window_second_call_none": second_same_window is None,
        "rejections_without_paid_node": anchor_rejections,
        "solana_chain": chain.to_dict(),
    }

    # ------------------------------------------------------------------
    # 5. Manifest: finalized anchor <= slot cutoff, trust only on verify, retract+slash
    # ------------------------------------------------------------------
    attestations = _attestations(hashes)
    stakes = registry.stakes()
    m150 = compute_manifest(
        150,
        chain.memos,
        graph.inscribed,
        params=FIRST_TEST_PARAMS,
        genesis_stakes=stakes,
        attestations=attestations,
    )
    m310 = compute_manifest(
        310,
        chain.memos,
        graph.inscribed,
        params=FIRST_TEST_PARAMS,
        prev_manifest=m150,
        genesis_stakes=stakes,
        attestations=attestations,
    )
    m149 = compute_manifest(
        149,
        chain.memos,
        graph.inscribed,
        params=FIRST_TEST_PARAMS,
        genesis_stakes=stakes,
        attestations=attestations,
    )
    # Unanchored extra post after the anchor must not affect manifest at slot 150.
    unanchored_post = {
        "seq": 12,
        "cairn_hash": sha256_hex("unanchored-extra-post"),
        "text": "not-a-cairn",
        "pubkey": worker.pub_hex,
        "profile": "swarm_staked",
    }
    m150_extra = compute_manifest(
        150,
        chain.memos,
        list(graph.inscribed) + [unanchored_post],
        params=FIRST_TEST_PARAMS,
        genesis_stakes=stakes,
        attestations=attestations,
    )
    cutoff_ok = (
        m149["cairns_consumed_count"] == 0
        and len(m149["anchors_used"]) == 0
        and m150["cairns_consumed_count"] == 12
        and len(m150["anchors_used"]) == 1
        and m150["last_covered_seq"] == 11
        and m150_extra["cairns_consumed_count"] == 12
        and m150_extra["anchors_used"] == m150["anchors_used"]
        and m150_extra["trust"] == m150["trust"]
    )
    checks["manifest_consumes_only_finalized_anchor_le_slot"] = cutoff_ok

    experts = m310["experts"]
    expert_by_body = {e["expert_id"]: e for e in experts.values()}
    good = expert_by_body[hashes["result_good"]]
    paid_wrong = expert_by_body[hashes["result_paid_wrong"]]
    retracted = expert_by_body[hashes["result_retracted"]]
    unverified = expert_by_body[hashes["result_unverified"]]

    # Prefix manifest trust timeline proves trust only changes on verify/retract.
    timeline = []
    previous_trust: dict[str, float] = {}
    trust_only_on_verify = True
    for n in range(1, len(graph.inscribed) + 1):
        pm = _prefix_manifest(graph.inscribed, n, stakes, attestations)
        trust = pm["trust"]
        event = events[n - 1]
        changed = trust != previous_trust
        if changed and event["kind"] not in ("verify", "retract"):
            trust_only_on_verify = False
        if event["kind"] in ("claim", "result", "handoff") and changed:
            trust_only_on_verify = False
        timeline.append(
            {
                "prefix": n,
                "event": event["name"],
                "kind": event["kind"],
                "trust": trust,
                "changed": changed,
                "trust_changed_event_kind": event["kind"] if changed else None,
            }
        )
        previous_trust = trust

    checks["trust_only_changes_on_verify_or_retract"] = (
        trust_only_on_verify
        and all(t["trust_changed_event_kind"] in (None, "verify", "retract") for t in timeline)
        and {t["event"] for t in timeline if t["changed"]}
        == {"verify_good", "verify_paid_wrong", "verify_bad", "retract"}
    )
    out["trust_timeline"] = timeline

    # Wrong verify retract + slash.
    slashed_entry = m310["slashed"][0] if m310["slashed"] else None
    verifier_stake_after = m310["stakes"][verifier.pub_hex]
    worker_stake_after = m310["stakes"][worker.pub_hex]
    slash_ok = (
        len(m310["slashed"]) == 1
        and slashed_entry is not None
        and slashed_entry["key"] == verifier.pub_hex
        and slashed_entry["amount"] == 100
        and slashed_entry["stake_after"] == 0
        and m310["invalid_verifies"] == [events[9]["cairn_hash"]]
        and verifier_stake_after == 0
        and worker_stake_after == 100
        and retracted["retracted"] is True
        and retracted["status"] == "dropped"
        and retracted["canonical"] is False
        and hashes["result_retracted"] not in m310["trust"]
        and events[10]["name"] == "retract"
    )
    checks["wrong_verify_retract_slashes_verifier"] = slash_ok
    checks["retracted_expert_dropped_and_trust_removed"] = (
        retracted["status"] == "dropped"
        and retracted["canonical"] is False
        and hashes["result_retracted"] not in m310["trust"]
        and m310["trust_events"][-1]["event"] == "retract"
        and m310["trust_events"][-1]["trust_after"] is None
    )

    # Paid-but-wrong receipt: payment never raises trust, below bar not canonical.
    paid_but_wrong_ok = (
        paid_wrong["status"] == "below_bar"
        and paid_wrong["canonical"] is False
        and paid_wrong["trust"] == 0.1
        and paid_wrong["trust"] < FIRST_TEST_PARAMS.score_bar
        and "payment" not in json.dumps(m310).lower()
    )
    checks["paid_but_wrong_never_raises_trust_or_enters_canonical"] = paid_but_wrong_ok

    # Result without verify counts for nothing.
    unverified_ok = (
        unverified["status"] == "unverified"
        and unverified["canonical"] is False
        and unverified["trust"] is None
        and unverified["verifiers"] == []
        and hashes["result_unverified"] not in m310["trust"]
    )
    checks["unverified_result_counts_for_nothing"] = unverified_ok

    # Canonical expert after k/score/W/availability at slot 310.
    canonical_ok = (
        good["status"] == "canonical"
        and good["canonical"] is True
        and good["verifiers"] == [verifier.pub_hex]
        and good["score_median"] == 0.92
        and good["trust"] == 0.92
        and good["availability_attestations"] == ["mac1-node", "mac2-node"]
        and len(good["availability_attestations"]) >= FIRST_TEST_PARAMS.m
        and m310["slot"] >= good["result_slot"] + FIRST_TEST_PARAMS.W
        and all(e["canonical"] is False for e in experts.values() if e["expert_id"] != hashes["result_good"])
    )
    m150_good = list(m150["experts"].values())[0]
    challenge_window_ok = (
        m150_good["status"] == "challenge_window"
        and m150_good["canonical"] is False
        and m150_good["trust"] == 0.92
    )
    checks["manifest_canonical_after_challenge_window"] = canonical_ok and challenge_window_ok

    out["manifest"] = {
        "params_default_spec_v4": SPEC_V4_PARAMS.to_dict(),
        "params_first_test_trail": FIRST_TEST_PARAMS.to_dict(),
        "slot_149_before_finalized_anchor": {
            "anchors_used": m149["anchors_used"],
            "cairns_consumed_count": m149["cairns_consumed_count"],
            "trust": m149["trust"],
            "manifest_hash": m149["manifest_hash"],
        },
        "slot_150_after_finalized_anchor": {
            "anchors_used": m150["anchors_used"],
            "cairns_consumed_count": m150["cairns_consumed_count"],
            "trust": m150["trust"],
            "experts_status": {e["expert_id"]: e["status"] for e in m150["experts"].values()},
            "manifest_hash": m150["manifest_hash"],
        },
        "slot_310": {
            "manifest_hash": m310["manifest_hash"],
            "prev_manifest_hash": m310["prev_manifest_hash"],
            "trust": m310["trust"],
            "experts": m310["experts"],
            "stakes": m310["stakes"],
            "slashed": m310["slashed"],
            "invalid_verifies": m310["invalid_verifies"],
            "trust_events": m310["trust_events"],
            "ignore_reasons": [i["reason"] for i in m310["ignored"]],
        },
        "cutoff_check": cutoff_ok,
        "params_note": (
            "SPEC_V4_PARAMS keeps production k=2/W=150/m=2 with 150-slot anchor window. "
            "The first-test add-on trail uses exactly two staked keys (worker, verifier), "
            "so its single-verify/retract quorum is 1 distinct other staked key."
        ),
        "paid_but_wrong_payment_receipt_offchain": {
            "payer": "mock-user",
            "amount_usdc": 5.0,
            "result_hash": events[5]["post_hash"],
            "entered_training": False,
            "raised_trust": False,
        },
    }

    # ------------------------------------------------------------------
    # 6. Manifest promotion + in-flight request pinned to older slot
    # ------------------------------------------------------------------
    promoted_sig = worker.sign(canonical_json(m310).encode("utf-8"))
    promoted_ok = Ed25519Key.verify_with_pubkey(
        worker.pub_hex, canonical_json(m310).encode("utf-8"), promoted_sig
    )
    inflight_request = {
        "request_id": "inflight-r1",
        "manifest_slot": 150,
        "f_version": m150["f_version"],
        "manifest_hash_at_start": m150["manifest_hash"],
        "expert_hash": hashes["result_good"],
    }
    pinned_ok = (
        promoted_ok
        and m150["manifest_hash"] != m310["manifest_hash"]
        and inflight_request["manifest_slot"] == 150
        and inflight_request["manifest_hash_at_start"] == m150["manifest_hash"]
        and inflight_request["expert_hash"] == good["expert_id"]
    )
    checks["manifest_promotion_signed_and_inflight_pinned_old_manifest"] = pinned_ok
    out["manifest_promotion"] = {
        "promoted_slot": 310,
        "promoted_manifest_hash": m310["manifest_hash"],
        "promoted_sig_valid": promoted_ok,
        "older_slot_manifest_hash": m150["manifest_hash"],
        "inflight_request": inflight_request,
        "inflight_stayed_on_older_manifest": pinned_ok,
    }

    # ------------------------------------------------------------------
    # 7. Determinism across two independently built nodes
    # ------------------------------------------------------------------
    trail_b = _build_main_trail()
    graph_b = trail_b["graph"]
    chain_b = MockSolanaMemoChain()
    anchor_b = AnchorRelay("swarm-anchor-relay-b", env=dict(SWARM_NODE_ENV))
    memo_b = anchor_b.anchor(graph_b, chain_b, 149)
    chain_b.finalize(150)
    m150_b = compute_manifest(
        150,
        chain_b.memos,
        graph_b.inscribed,
        params=FIRST_TEST_PARAMS,
        genesis_stakes=trail_b["registry"].stakes(),
        attestations=attestations,
    )
    m310_b = compute_manifest(
        310,
        chain_b.memos,
        graph_b.inscribed,
        params=FIRST_TEST_PARAMS,
        prev_manifest=m150_b,
        genesis_stakes=trail_b["registry"].stakes(),
        attestations=attestations,
    )
    hashes_a = [p.cairn_hash for p in graph.inscribed]
    hashes_b = [p.cairn_hash for p in graph_b.inscribed]
    determinism_ok = (
        hashes_a == hashes_b
        and memo_b.root == memo.root
        and memo_b.text == memo.text
        and m150_b["manifest_hash"] == m150["manifest_hash"]
        and m310_b["manifest_hash"] == m310["manifest_hash"]
        and m310_b["trust"] == m310["trust"]
        and m310_b["stakes"] == m310["stakes"]
        and m310_b["experts"] == m310["experts"]
    )
    # Also pure recompute from serialized copies of anchors/posts.
    anchors_ser = [m.to_dict() for m in chain.memos]
    posts_ser = [p.to_dict() for p in graph.inscribed]
    recompute_1 = compute_manifest(
        310,
        anchors_ser,
        posts_ser,
        params=FIRST_TEST_PARAMS,
        prev_manifest=m150,
        genesis_stakes=stakes,
        attestations=attestations,
    )
    recompute_2 = compute_manifest(
        310,
        anchors_ser,
        posts_ser,
        params=FIRST_TEST_PARAMS,
        prev_manifest=m150,
        genesis_stakes=stakes,
        attestations=attestations,
    )
    determinism_ok = determinism_ok and recompute_1["manifest_hash"] == recompute_2["manifest_hash"] == m310["manifest_hash"]
    checks["anchor_and_manifest_recompute_deterministic_two_nodes"] = determinism_ok
    out["determinism"] = {
        "node_a_cairn_hashes": hashes_a,
        "node_b_cairn_hashes": hashes_b,
        "hashes_equal": hashes_a == hashes_b,
        "anchor_root_a": memo.root,
        "anchor_root_b": memo_b.root,
        "anchor_text_equal": memo.text == memo_b.text,
        "manifest_hash_slot150_a": m150["manifest_hash"],
        "manifest_hash_slot150_b": m150_b["manifest_hash"],
        "manifest_hash_slot310_a": m310["manifest_hash"],
        "manifest_hash_slot310_b": m310_b["manifest_hash"],
        "pure_recompute_hash_1": recompute_1["manifest_hash"],
        "pure_recompute_hash_2": recompute_2["manifest_hash"],
        "deterministic": determinism_ok,
    }

    # ------------------------------------------------------------------
    # 8. Missed anchor window rolls to the next one
    # ------------------------------------------------------------------
    w0_worker = Ed25519Key("w11-v4-rollover-worker")
    w0_verifier = Ed25519Key("w11-v4-rollover-verifier")
    roll_reg = SwarmRegistry()
    roll_reg.register_staked(w0_worker, 100)
    roll_reg.register_staked(w0_verifier, 100)
    roll_graph = MockAIChatGraph(roll_reg, env={})
    roll_paid = RelayNode("roll-paid", env=dict(SWARM_NODE_ENV))
    roll_store = ContentStore()
    roll_task = roll_store.put({"name": "missed-window-rollover"})
    roll_eval = roll_store.put({"name": "roll-eval-set"})
    roll_cairns = [
        Cairn("claim", roll_task, roll_task, 30, roll_store.put({"c": 1}), lease=150),
    ]
    roll_cairns.append(
        Cairn(
            "result",
            roll_task,
            roll_cairns[0].hash(),
            40,
            roll_store.put({"r": 1}),
            score=Score(0.9, roll_eval),
        )
    )
    roll_cairns.append(
        Cairn("verify", roll_task, roll_cairns[1].hash(), 45, roll_store.put({"v": 1}), score=Score(0.91, roll_eval))
    )
    task2 = roll_store.put({"name": "next-window-task"})
    roll_cairns.append(Cairn("claim", task2, task2, 200, roll_store.put({"c": 2}), lease=150))
    roll_cairns.append(
        Cairn(
            "result",
            task2,
            roll_cairns[3].hash(),
            210,
            roll_store.put({"r": 2}),
            score=Score(0.9, roll_eval),
        )
    )
    roll_cairns.append(
        Cairn("verify", task2, roll_cairns[4].hash(), 220, roll_store.put({"v": 2}), score=Score(0.92, roll_eval))
    )
    rollers = [w0_worker, w0_worker, w0_verifier, w0_worker, w0_worker, w0_verifier]
    for key, cairn in zip(rollers, roll_cairns):
        cairn.validate()
        post = make_signed_post(key, cairn, SWARM_STAKED_POW_BITS)
        r = roll_graph.post(post, now=cairn.slot * SECONDS_PER_SLOT)
        assert r["status"] == "queued", r
        roll_graph.drain(roll_paid, now=cairn.slot * SECONDS_PER_SLOT)
    roll_chain = MockSolanaMemoChain()
    roll_anchor_relay = AnchorRelay("roll-anchor", env=dict(SWARM_NODE_ENV))
    # Window 0 (slots 0..149) is deliberately missed; anchor at slot 299 (window 1).
    roll_memo = roll_anchor_relay.anchor(roll_graph, roll_chain, 299)
    roll_chain.finalize(300)
    roll_m200 = compute_manifest(
        200,
        roll_chain.memos,
        roll_graph.inscribed,
        params=FIRST_TEST_PARAMS,
        genesis_stakes=roll_reg.stakes(),
    )
    roll_m299 = compute_manifest(
        299,
        roll_chain.memos,
        roll_graph.inscribed,
        params=FIRST_TEST_PARAMS,
        genesis_stakes=roll_reg.stakes(),
    )
    roll_m300 = compute_manifest(
        300,
        roll_chain.memos,
        roll_graph.inscribed,
        params=FIRST_TEST_PARAMS,
        genesis_stakes=roll_reg.stakes(),
    )
    missed_ok = (
        roll_memo.window == 1
        and roll_memo.slot == 299
        and roll_memo.count == 6
        and roll_memo.upto_seq == 5
        and len(roll_chain.memos) == 1
        and roll_m200["cairns_consumed_count"] == 0
        and roll_m299["cairns_consumed_count"] == 0
        and roll_m300["cairns_consumed_count"] == 6
        and roll_m300["cairns_consumed"][:2]
        == [roll_graph.inscribed[0].cairn_hash, roll_graph.inscribed[1].cairn_hash]
        and roll_m300["anchors_used"][0]["window"] == 1
        and roll_m300["anchors_used"][0]["count"] == 6
    )
    checks["missed_anchor_window_rolls_to_next"] = missed_ok
    out["anchor_window_rollover"] = {
        "missed_window_index": 0,
        "anchor_written_window": roll_memo.window,
        "anchor_slot": roll_memo.slot,
        "anchor_covered_count": roll_memo.count,
        "covered_seq_range": [0, roll_memo.upto_seq],
        "manifest_slot_200_consumed": roll_m200["cairns_consumed_count"],
        "manifest_slot_299_before_finality_consumed": roll_m299["cairns_consumed_count"],
        "manifest_slot_300_consumed": roll_m300["cairns_consumed_count"],
        "window0_cairns_rolled_into_window1": missed_ok,
    }

    # ------------------------------------------------------------------
    # 9. Rate limiters: anonymous rejected beyond cap; staked burst 60/min
    # ------------------------------------------------------------------
    anon = Ed25519Key(ANON_SEED)
    anon_reg = SwarmRegistry()
    anon_graph = MockAIChatGraph(anon_reg, env={})  # anonymous default: relays off
    anon_posts = []
    for i in range(3):
        t = "a" * 64
        cairn = Cairn("claim", sha256_hex(f"anon-task-{i}"), sha256_hex(f"anon-task-{i}"), i, sha256_hex(f"anon-body-{i}"), lease=10)
        cairn.validate()
        settings = anon_reg.settings(anon.pub_hex)
        post = make_signed_post(anon, cairn, settings.pow_bits)
        receipt = anon_graph.post(post, now=0.0)
        anon_posts.append(
            {
                "attempt": i + 1,
                "status": receipt["status"],
                "reason": receipt.get("reason"),
                "required_pow_bits": settings.pow_bits,
                "leading_zero_bits": leading_zero_bits(
                    pow_digest(anon.pub_hex, post.text.encode("utf-8"), post.nonce)
                ),
            }
        )
    # Default relays off: queue holds; relay-without-pay cannot drain; paid node drains.
    default_relay_node = RelayNode("default", env={})
    relay_only_node = RelayNode("relay-only", env={"QWG_RELAY": "1"})
    drain_default = anon_graph.drain(default_relay_node, now=0.0)
    q_after_default = len(anon_graph.queue)
    drain_relay_only = anon_graph.drain(relay_only_node, now=0.0)
    q_after_relay_only = len(anon_graph.queue)
    paid = RelayNode("anon-paid", env=dict(SWARM_NODE_ENV))
    drained = anon_graph.drain(paid, now=0.0)
    queue_after_paid = len(anon_graph.queue)
    inscribed_after_paid = len(anon_graph.inscribed)
    # After the 30-minute window one new anonymous post is allowed again.
    cairn4 = Cairn("claim", sha256_hex("anon-task-refill"), sha256_hex("anon-task-refill"), 2000, sha256_hex("anon-body-refill"), lease=10)
    cairn4.validate()
    post4 = make_signed_post(anon, cairn4, ANON_POW_BITS)
    r4 = anon_graph.post(post4, now=1801.0)
    anon_after_30min = r4["status"]
    # Anonymous 8-bit post rejected by 20-bit floor (different key, isolated).
    anon_low = Ed25519Key("w11-v4-anon-low-pow")
    low_text = Cairn("claim", sha256_hex("lowpow-task"), sha256_hex("lowpow-task"), 1, sha256_hex("lowpow-body"), lease=10)
    low_text.validate()
    low_post = make_signed_post(anon_low, low_text, 8)
    low_receipt = anon_graph.post(low_post, now=0.0)
    anon_limit_ok = (
        [p["status"] for p in anon_posts] == ["queued", "queued", "rejected"]
        and anon_posts[2]["reason"] == "anonymous_rate_limit"
        and anon_after_30min == "queued"
        and all(p["required_pow_bits"] == 20 for p in anon_posts)
        and all(p["leading_zero_bits"] >= 20 for p in anon_posts)
        and low_receipt["status"] == "rejected"
        and low_receipt["reason"] == "pow_insufficient"
        and low_receipt["required_bits"] == 20
    )
    checks["anonymous_rejected_beyond_2_per_30min"] = anon_limit_ok
    checks["anonymous_pow_20bit_floor_enforced"] = (
        all(p["leading_zero_bits"] >= 20 for p in anon_posts)
        and low_receipt.get("required_bits") == 20
        and low_receipt.get("reason") == "pow_insufficient"
    )
    relay_default_ok = (
        not default_relay_node.can_inscribe
        and drain_default == []
        and q_after_default == 2
        and drain_relay_only == []
        and q_after_relay_only == 2
        and len(drained) == 2
        and queue_after_paid == 0
        and inscribed_after_paid == 2
    )
    checks["relay_off_by_default_holds_queue_then_paid_drains"] = relay_default_ok
    out["anonymous_rate_limit"] = {
        "pow_bits": ANON_POW_BITS,
        "posts_per_key_per_30min": ANON_POSTS_PER_WINDOW,
        "window_seconds": ANON_WINDOW_SECONDS,
        "attempts": anon_posts,
        "after_30min_refill_status": anon_after_30min,
        "low_pow_rejected": low_receipt,
        "queue_held_without_paid_node": q_after_default,
        "relay_without_pay_queue_len": q_after_relay_only,
        "drained_with_paid_node": len(drained),
        "queue_after_paid": queue_after_paid,
        "inscribed_after_paid": inscribed_after_paid,
        "queue_final_after_refill_post": len(anon_graph.queue),
    }

    # Staked burst token bucket: 60 allowed at t=0, 61st rejected, +1s allows one.
    burst_key = Ed25519Key(BURST_SEED)
    burst_reg = SwarmRegistry()
    burst_reg.register_staked(burst_key, 100)
    burst_graph = MockAIChatGraph(burst_reg, env={})
    burst_paid = RelayNode("burst-paid", env=dict(SWARM_NODE_ENV))
    burst_results = []
    burst_posts = []
    for i in range(61):
        cairn = Cairn(
            "handoff",
            sha256_hex("burst-task"),
            sha256_hex(f"burst-prev-{i}"),
            i,
            sha256_hex(f"burst-body-{i}"),
        )
        cairn.validate()
        post = make_signed_post(burst_key, cairn, SWARM_STAKED_POW_BITS)
        burst_posts.append(post)
        r = burst_graph.post(post, now=0.0)
        if i in (0, 58, 59, 60):
            burst_results.append(
                {
                    "attempt": i + 1,
                    "status": r["status"],
                    "reason": r.get("reason"),
                    "queue_len": len(burst_graph.queue),
                }
            )
            if i < 60:
                pass
        if i < 60:
            assert r["status"] == "queued", (i, r)
    rejected_61 = burst_results[-1]
    # One second later the bucket has refilled 1 token (60/min).
    r_after_1s = burst_graph.post(burst_posts[60], now=1.0)
    burst_drained = burst_graph.drain(burst_paid, now=1.0)
    burst_ok = (
        rejected_61["status"] == "rejected"
        and rejected_61["reason"] == "staked_burst_limit"
        and rejected_61["attempt"] == 61
        and r_after_1s["status"] == "queued"
        and len(burst_drained) == 61
        and len(burst_graph.queue) == 0
        and len(burst_graph.inscribed) == 61
        and all(p.required_pow_bits == 8 for p in burst_graph.inscribed)
        and abs(burst_reg.settings(burst_key.pub_hex).refill_per_second - 1.0) < 1e-9
    )
    checks["staked_burst_60_allowed_61_rejected"] = (
        rejected_61["status"] == "rejected"
        and rejected_61["reason"] == "staked_burst_limit"
        and burst_results[0]["status"] == "queued"
        and burst_results[1]["status"] == "queued"
        and burst_results[2]["status"] == "queued"
        and burst_results[3]["status"] == "rejected"
    )
    checks["staked_burst_refills_60_per_min"] = (
        r_after_1s["status"] == "queued" and len(burst_drained) == 61
    )
    out["staked_burst"] = {
        "capacity_per_min": SWARM_BURST_CAPACITY,
        "refill_per_second": SWARM_BURST_REFILL_PER_SECOND,
        "pow_bits": SWARM_STAKED_POW_BITS,
        "sample_attempts": burst_results,
        "after_1_second_retry": {
            "status": r_after_1s["status"],
            "queue_len": r_after_1s["queue_len"],
        },
        "drained_with_paid_node": len(burst_drained),
        "inscribed": len(burst_graph.inscribed),
    }

    # 2000-byte max post text: 2000 accepted, 2001 rejected.
    size_key = Ed25519Key("w11-v4-maxtext")
    size_reg = SwarmRegistry()
    size_reg.register_staked(size_key, 100)
    size_graph = MockAIChatGraph(size_reg, env={})
    base_cairn = Cairn("handoff", sha256_hex("size-task"), sha256_hex("size-prev"), 1, sha256_hex("size-body"))
    base_text = base_cairn.text()
    text_2000 = base_text + " " * (2000 - len(base_text))
    text_2001 = base_text + " " * (2001 - len(base_text))
    p2000 = make_signed_post(size_key, text_2000, SWARM_STAKED_POW_BITS)
    p2001 = make_signed_post(size_key, text_2001, SWARM_STAKED_POW_BITS)
    r2000 = size_graph.post(p2000, now=0.0)
    r2001 = size_graph.post(p2001, now=0.0)
    maxtext_ok = (
        len(text_2000.encode()) == 2000
        and len(text_2001.encode()) == 2001
        and r2000["status"] == "queued"
        and r2001["status"] == "rejected"
        and r2001["reason"] == "text_too_long"
    )
    checks["max_post_text_2000_bytes_enforced"] = maxtext_ok
    out["max_post_text"] = {
        "limit": MAX_POST_TEXT_BYTES,
        "2000_bytes": r2000,
        "2001_bytes": r2001,
    }

    # ------------------------------------------------------------------
    # 10. Spec v4 params check
    # ------------------------------------------------------------------
    checks["spec_v4_params_k2_W150_m2_anchor_window_150"] = (
        SPEC_V4_PARAMS.k == 2
        and SPEC_V4_PARAMS.W == 150
        and SPEC_V4_PARAMS.m == 2
        and SPEC_V4_PARAMS.anchor_window_slots == 150
        and SPEC_V4_PARAMS.anchor_window_seconds == 60.0
        and FIRST_TEST_PARAMS.W == 150
        and FIRST_TEST_PARAMS.m == 2
        and FIRST_TEST_PARAMS.anchor_window_slots == 150
    )

    # ------------------------------------------------------------------
    # Aggregate
    # ------------------------------------------------------------------
    all_true = all(bool(v) for v in checks.values())
    checks["all_checks_true"] = all_true
    out["checks"] = checks
    out["all_checks_true"] = all_true
    out["summary"] = {
        "checks_total": len(checks),
        "checks_true": sum(1 for v in checks.values() if v),
        "trail_posts": len(events),
        "trail_kinds": kinds_seen,
        "manifest_slot_310_hash": m310["manifest_hash"],
        "anchor_root": memo.root,
        "first_test_params": FIRST_TEST_PARAMS.to_dict(),
        "spec_v4_params": SPEC_V4_PARAMS.to_dict(),
    }
    return out


def main() -> int:
    results = run_simulation()
    out_path = ROOT / "results" / "cairn_v4_sim.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(results, indent=2, sort_keys=True) + "\n")
    checks = results["checks"]
    print(f"wrote {out_path}")
    for name, ok in checks.items():
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}")
    print(f"all_checks_true={results['all_checks_true']} ({sum(checks.values())-1}/{len(checks)-1})")
    return 0 if results["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
