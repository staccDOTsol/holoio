#!/usr/bin/env python3
"""Anchor clock simulation (REBUILD v2 step 3, holo-agave on chi-1).

Runs the full 1-minute (~150 Solana slots) anchor clock scenario end to end:
inscribed qwg/cairn/1 collection (non-cairn text ignored), merkle root +
inclusion proofs, anchor ed25519 memo tx, mock Solana node finality
(processed vs confirmed vs finalized), cutoff-at-slot-S replay, late cairn
rollover, missed-tick recovery, idempotent one-anchor-per-window with node
rejecting double anchors, tamper/conflict rejection, f_version filter, and
two independent nodes recomputing the identical covered-cairn set and
manifest input hash.

Writes results/anchor_clock_sim.json with all_checks true on success.
"""

from __future__ import annotations

import copy
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from swarm.anchor_clock import (  # noqa: E402
    ANCHOR_SIGNED_FIELDS,
    ANCHOR_WINDOW_SECONDS,
    ANCHOR_WINDOW_SLOTS,
    EMPTY_MERKLE_ROOT,
    FIRST_TEST_PARAMS,
    SCHEMA_ANCHOR,
    AnchorClock,
    AnchorParams,
    DuplicateAnchorError,
    KeyPair,
    MockGraphBus,
    MockSolanaNode,
    anchor_tx_sig,
    canonical_json,
    key_from_seed,
    leaf_event,
    make_cairn,
    merkle_root,
    replay,
    replay_with_node,
    sha256_hex,
    validate_cairn_schema,
    verify_anchor_record,
    verify_merkle_proof,
    verify_signature,
    window_bounds,
    window_of,
)

RESULTS_DIR = ROOT / "results"
OUT_PATH = RESULTS_DIR / "anchor_clock_sim.json"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def task_hash(tag: str) -> str:
    return sha256_hex(f"task:{tag}".encode())


def body_hash(tag: str) -> str:
    return sha256_hex(f"body:{tag}".encode())


def make_claim(tag: str, slot: int = 0, lease: int = 150) -> dict:
    return make_cairn(
        "claim", task=task_hash(tag), prev=task_hash(tag), slot=slot,
        body=body_hash(tag + ":claim"), lease=lease,
    )


def make_result(tag: str, slot: int = 0, value: float = 0.75) -> dict:
    return make_cairn(
        "result", task=task_hash(tag), prev=task_hash(tag), slot=slot,
        body=body_hash(tag + ":result"),
        score={"value": value, "eval_set": task_hash("evalset")},
    )


def make_verify(tag: str, slot: int = 0, value: float = 0.76) -> dict:
    return make_cairn(
        "verify", task=task_hash(tag), prev=task_hash(tag), slot=slot,
        body=body_hash(tag + ":verify"),
        score={"value": value, "eval_set": task_hash("evalset")},
    )


def make_handoff(tag: str, slot: int = 0) -> dict:
    return make_cairn(
        "handoff", task=task_hash(tag), prev=task_hash(tag), slot=slot,
        body=body_hash(tag + ":handoff"),
    )


def make_retract(tag: str, slot: int = 0) -> dict:
    return make_cairn(
        "retract", task=task_hash(tag), prev=task_hash(tag), slot=slot,
        body=body_hash(tag + ":retract"),
    )


def signed_anchor(
    key: KeyPair,
    window_id: int,
    *,
    slot: int,
    merkle_root: str,
    cairn_count: int = 1,
    f_version: str = "f1",
    window_slots: int = ANCHOR_WINDOW_SLOTS,
) -> dict:
    payload = {
        "schema": SCHEMA_ANCHOR,
        "window_id": window_id,
        "window_slots": window_slots,
        "slot": slot,
        "merkle_root": merkle_root,
        "cairn_count": cairn_count,
        "f_version": f_version,
        "anchor_pubkey": key.pubkey,
    }
    sig = key.sign(canonical_json(payload))
    start, end = window_bounds(window_id, window_slots)
    anchor = dict(payload)
    anchor.update(
        {
            "signature": sig,
            "tx_sig": anchor_tx_sig(payload, sig),
            "window_start_slot": start,
            "window_end_slot": end,
        }
    )
    return anchor


# ---------------------------------------------------------------------------
# main node scenario (built twice, in different insertion orders)
# ---------------------------------------------------------------------------
def initial_posts():
    """(kind, seq, author, inscribed_slot, payload) list before ticking."""
    cairns = [
        ("cairn", 0, "worker-a", 10, make_claim("taskA", slot=0)),
        ("cairn", 1, "worker-a", 40, make_result("taskA", slot=1, value=0.81)),
        ("cairn", 2, "verifier-a", 165, make_verify("taskA", slot=2, value=0.82)),
        ("cairn", 3, "worker-a", 190, make_claim("taskB", slot=3)),
        ("cairn", 4, "worker-b", 310, make_result("taskB", slot=4, value=0.77)),
        ("cairn", 5, "verifier-b", 330, make_verify("taskB", slot=5, value=0.78)),
        ("cairn", 6, "worker-b", 460, make_handoff("taskC", slot=6)),
        ("cairn", 7, "verifier-a", 470, make_retract("taskD", slot=7)),
    ]
    noise = [
        ("noise", 100, "spam-social", 5, "gm frens, no schema"),
        ("noise", 101, "spam-malformed", 6, "{this is not json"),
        ("noise", 102, "spam-vouch", 7, json.dumps({"schema": "qwg/vouch/1", "type": "vouch", "score": 1.0})),
        ("noise", 103, "spam-tip", 8, json.dumps({"type": "tip", "amount": 42})),
        ("noise", 104, "spam-social", 9, "vouch @worker-a score 1.0"),
        ("noise", 105, "spam-cairn2", 11, json.dumps({"schema": "qwg/cairn/2", "kind": "claim", "task": "x"})),
    ]
    bad = make_claim("bad", slot=0)
    del bad["body"]
    noise.append(("noise", 106, "spam-invalid-cairn", 12, json.dumps(bad)))
    return cairns, noise


def run_node(tag: str, reverse: bool = False) -> dict:
    key = key_from_seed("anchor-sim-seed", "anchor")
    node = MockSolanaNode(processed_slot=149, confirmed_slot=145, finalized_slot=140)
    graph = MockGraphBus()
    cairns, noise = initial_posts()
    items = [("cairn", c) for c in cairns] + [("noise", n) for n in noise]
    if reverse:
        items = list(reversed(items))
    for kind, item in items:
        if kind == "cairn":
            _, seq, author, slot, cairn = item
            graph.post_raw(
                canonical_json(cairn).decode("utf-8"),
                author=author,
                inscribed_slot=slot,
                seq=seq,
            )
        else:
            _, seq, author, slot, text = item
            graph.post_raw(text, author=author, inscribed_slot=slot, seq=seq)

    out: dict = {
        "tag": tag,
        "ignored_post_count": len(graph.ignored_posts),
        "collected_initial": len(graph.inscribed_cairns()),
        "cairn_post_hashes": sorted(r["post_hash"] for r in graph.inscribed_cairns()),
        "noise_post_hashes": sorted(p["post_hash"] for p in graph.ignored_posts),
        "commitments_initial": node.read_commitments(),
    }

    clock = AnchorClock(key, node, graph)

    # --- window 0: tick at slot 149 -------------------------------------
    tick0 = clock.tick(149)
    a0 = tick0["new_anchors"][0]
    out["tick0"] = {
        "now_slot": tick0["now_slot"],
        "window_of_now": tick0["window_of_now"],
        "finalized_slot": tick0["finalized_slot"],
        "confirmed_slot": tick0["confirmed_slot"],
        "processed_slot": tick0["processed_slot"],
        "recovered_windows": tick0["recovered_windows"],
        "anchor": a0,
    }
    out["a0_status_processed_before"] = node.get_signature_status(a0["tx_sig"], "processed")
    out["a0_status_finalized_before"] = node.get_signature_status(a0["tx_sig"], "finalized")
    anchors_w0 = clock.all_anchors()
    records_w0 = graph.published_records()
    out["replay_unfinalized_at_149"] = replay(
        anchors_w0, records_w0, 149, finalized_slot=node.get_slot("finalized")
    )
    out["replay_cutoff_148"] = replay(
        anchors_w0, records_w0, 148, finalized_slot=node.get_slot("finalized")
    )
    node.confirm_through(149)
    out["replay_confirmed_at_149"] = replay(
        clock.all_anchors(), graph.published_records(), 149,
        finalized_slot=node.get_slot("finalized"),
    )
    node.finalize_through(149)
    out["a0_status_finalized_after"] = node.get_signature_status(a0["tx_sig"], "finalized")
    out["replay_after_finalize_at_149"] = replay_with_node(
        clock.all_anchors(), graph.published_records(), node, 149
    )

    # --- late cairn: inscribed inside window 0 but shows up after anchor --
    late = make_result("late", slot=120, value=0.79)
    graph.post_raw(
        canonical_json(late).decode("utf-8"), author="late-author", inscribed_slot=120, seq=50
    )
    out["late_cairn"] = late
    node.advance(processed=299, confirmed=299, finalized=299)
    tick1 = clock.tick(299)
    a1 = tick1["new_anchors"][0]
    out["tick1"] = {
        "new_windows": [a["window_id"] for a in tick1["new_anchors"]],
        "recovered_windows": tick1["recovered_windows"],
        "anchor": a1,
    }
    late_rec = [r for r in graph.inscribed_cairns() if r["cairn"] == late][0]
    out["late_window_id"] = late_rec.get("anchor_window_id")
    out["late_post_hash"] = late_rec["post_hash"]
    out["replay_at_299"] = replay_with_node(
        clock.all_anchors(), graph.published_records(), node, 299
    )

    # --- missed tick for window 2: timer jumps from 299 to 599 (window 3) -
    node.advance(processed=599, confirmed=599, finalized=599)
    tick2 = clock.tick(599)
    out["tick2"] = {
        "now_slot": tick2["now_slot"],
        "window_of_now": tick2["window_of_now"],
        "new_windows": [a["window_id"] for a in tick2["new_anchors"]],
        "recovered_windows": tick2["recovered_windows"],
        "anchors": tick2["new_anchors"],
        "next_window": tick2["next_window"],
    }
    out["replay_at_599"] = replay_with_node(
        clock.all_anchors(), graph.published_records(), node, 599
    )
    out["replay_at_449"] = replay_with_node(
        clock.all_anchors(), graph.published_records(), node, 449
    )

    # --- empty window 4 anchor -------------------------------------------
    node.advance(processed=749, confirmed=749, finalized=749)
    tick3 = clock.tick(749)
    out["tick3_empty_anchor"] = tick3["new_anchors"][0]

    # --- idempotency / no double anchor ----------------------------------
    tx_count_before = node.snapshot()["tx_count"]
    again0 = clock.anchor_window(0)
    again1 = clock.anchor_window(1)
    tick_again = clock.tick(749)
    tick_again2 = clock.tick(749)
    out["idempotent_anchor_equal"] = (again0 == a0) and (again1 == a1)
    out["idempotent_again_tick_new"] = len(tick_again["new_anchors"])
    out["idempotent_again_tick_reused"] = len(tick_again["reused_anchors"])
    out["tx_count_before_idem"] = tx_count_before
    out["tx_count_after_idem"] = node.snapshot()["tx_count"]
    out["idempotent_replays"] = clock.idempotent_replays
    out["memo_submissions"] = clock.memo_submissions

    dup_payload = {
        "schema": SCHEMA_ANCHOR,
        "window_id": 0,
        "window_slots": ANCHOR_WINDOW_SLOTS,
        "slot": node.get_slot("processed"),
        "merkle_root": sha256_hex(b"alt-root-for-window-0"),
        "cairn_count": 1,
        "f_version": clock.params.f_version,
        "anchor_pubkey": key.pubkey,
    }
    dup_sig = key.sign(canonical_json(dup_payload))
    dup_rejected = False
    dup_error = ""
    try:
        node.submit_memo_tx(dup_payload, dup_sig)
    except DuplicateAnchorError as exc:
        dup_rejected = True
        dup_error = str(exc)
    out["duplicate_rejected"] = dup_rejected
    out["duplicate_error"] = dup_error
    out["rejected_double_anchors"] = node.rejected_double_anchors

    # --- final exports + monotonic cutoff --------------------------------
    anchors = clock.all_anchors()
    records = graph.published_records()
    out["anchors"] = anchors
    out["records"] = records
    out["node_snapshot"] = node.snapshot()
    out["anchors_summary"] = [
        {
            "window_id": a["window_id"],
            "slot": a["slot"],
            "window_start_slot": a["window_start_slot"],
            "window_end_slot": a["window_end_slot"],
            "cairn_count": a["cairn_count"],
            "merkle_root": a["merkle_root"],
            "f_version": a["f_version"],
            "signature": a["signature"],
            "tx_sig": a["tx_sig"],
            "finalized_slot_at_write": a["finalized_slot_at_write"],
        }
        for a in anchors
    ]
    out["replay_at_749"] = replay_with_node(anchors, records, node, 749)
    cutoff_slots = [148, 149, 299, 449, 599, 700, 749]
    out["cutoff_curve"] = [
        {
            "slot": S,
            "covered_cairn_count": replay_with_node(anchors, records, node, S)["covered_cairn_count"],
            "manifest_input_hash": replay_with_node(anchors, records, node, S)["manifest_input_hash"],
        }
        for S in cutoff_slots
    ]

    # --- proof verification over every record ----------------------------
    anchors_by_window = {a["window_id"]: a for a in anchors}
    proofs_ok = True
    for rec in records:
        a = anchors_by_window.get(rec.get("anchor_window_id"))
        if a is None or not verify_merkle_proof(
            leaf_event(rec), rec.get("proof"), a["merkle_root"]
        ):
            proofs_ok = False
    out["all_proofs_verify"] = proofs_ok
    out["anchor_records_valid"] = all(verify_anchor_record(a)["ok"] for a in anchors)

    # --- replay purity: no input mutation ---------------------------------
    anchors_snapshot = copy.deepcopy(anchors)
    records_snapshot = copy.deepcopy(records)
    replay_with_node(anchors, records, node, 749)
    out["replay_no_mutation"] = (
        anchors == anchors_snapshot and records == records_snapshot
    )

    # --- shuffled input replay identical ----------------------------------
    rng = random.Random(1214)
    baseline = replay_with_node(anchors, records, node, 749)
    shuffled_equal = True
    for _ in range(6):
        a_shuf = copy.deepcopy(anchors)
        r_shuf = copy.deepcopy(records)
        rng.shuffle(a_shuf)
        rng.shuffle(r_shuf)
        if replay_with_node(a_shuf, r_shuf, node, 749) != baseline:
            shuffled_equal = False
    out["shuffled_replay_identical"] = shuffled_equal

    # keep objects out of the JSON serialization (strip later)
    out["_node"] = node
    out["_clock"] = clock
    out["_graph"] = graph
    out["_key"] = key
    out["_baseline_749"] = baseline
    return out


# ---------------------------------------------------------------------------
# single-window tamper scenario
# ---------------------------------------------------------------------------
def run_tamper_scenario() -> dict:
    key = key_from_seed("tamper-seed", "anchor")
    node = MockSolanaNode(processed_slot=149, confirmed_slot=149, finalized_slot=149)
    graph = MockGraphBus()
    cairns = [
        make_claim("tamper0", slot=0),
        make_result("tamper0", slot=1),
        make_verify("tamper0", slot=2),
    ]
    for i, c in enumerate(cairns):
        graph.post_cairn(c, author=f"author{i}", inscribed_slot=10 + i)
    clock = AnchorClock(key, node, graph)
    anchor = clock.tick(149)["new_anchors"][0]
    node.confirm_through(149)
    node.finalize_through(149)
    records = graph.published_records()
    baseline = replay_with_node(clock.all_anchors(), records, node, 149)
    assert baseline["covered_cairn_count"] == 3

    # tampered root, not re-signed -> bad signature
    bad_root = copy.deepcopy(anchor)
    bad_root["merkle_root"] = sha256_hex(b"tampered-root")
    bad_root_anchor = replay([bad_root], records, 149, finalized_slot=149)
    bad_root_unsigned = copy.deepcopy(anchor)
    bad_root_unsigned["merkle_root"] = sha256_hex(b"tampered-root")
    # (same thing; kept explicit name for the check payload below)

    # tampered root re-signed by the anchor key -> proofs fail
    forged_root = signed_anchor(
        key,
        0,
        slot=anchor["slot"],
        merkle_root=sha256_hex(b"forged-root"),
        cairn_count=3,
    )
    forged_root_res = replay([forged_root], records, 149, finalized_slot=149)

    # attacker key re-signing the original root -> untrusted pubkey rejected
    attacker = key_from_seed("attacker-seed", "attacker")
    forged_key = signed_anchor(
        attacker,
        0,
        slot=anchor["slot"],
        merkle_root=anchor["merkle_root"],
        cairn_count=3,
    )
    forged_key_res = replay(
        [forged_key], records, 149, finalized_slot=149, trusted_pubkeys={key.pubkey}
    )
    forged_key_res_pk = replay(
        [forged_key], records, 149, finalized_slot=149, anchor_pubkey=key.pubkey
    )

    # tampered cairn body -> proof fails, other 2 stay covered
    tampered_records = copy.deepcopy(records)
    tampered_records[1]["cairn"]["body"] = sha256_hex(b"tampered body")
    tampered_res = replay(clock.all_anchors(), tampered_records, 149, finalized_slot=149)

    # tampered proof sibling -> proof fails
    tampered_proof_records = copy.deepcopy(records)
    tampered_proof_records[0]["proof"][0]["hash"] = sha256_hex(b"bad-sibling")
    tampered_proof_res = replay(
        clock.all_anchors(), tampered_proof_records, 149, finalized_slot=149
    )

    # tampered signature -> invalid anchor
    bad_sig = copy.deepcopy(anchor)
    ch = "0" if bad_sig["signature"][0] != "0" else "1"
    bad_sig["signature"] = ch + bad_sig["signature"][1:]
    bad_sig_res = replay([bad_sig], records, 149, finalized_slot=149)

    # conflicting double anchor for window 0 -> both excluded
    rival = signed_anchor(
        key,
        0,
        slot=anchor["slot"],
        merkle_root=merkle_root([{"rival": 1}]),
        cairn_count=1,
    )
    conflict_res = replay([anchor, rival], records, 149, finalized_slot=149)
    conflict_rev = replay([rival, anchor, rival], records, 149, finalized_slot=149)

    # f_version filter
    fver_res = replay(clock.all_anchors(), records, 149, finalized_slot=149, f_version="f0")

    return {
        "key": key,
        "anchor": anchor,
        "records": records,
        "baseline": baseline,
        "bad_root_anchor": bad_root_anchor,
        "forged_root": forged_root_res,
        "forged_key": forged_key_res,
        "forged_key_pk": forged_key_res_pk,
        "tampered_cairn": tampered_res,
        "tampered_proof": tampered_proof_res,
        "bad_signature": bad_sig_res,
        "conflict": conflict_res,
        "conflict_rev": conflict_rev,
        "f_version": fver_res,
    }


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def main() -> int:
    params = AnchorParams()
    checks: dict[str, bool] = {}
    details: dict = {}

    node_a = run_node("nodeA", reverse=False)
    node_b = run_node("nodeB", reverse=True)
    tamper = run_tamper_scenario()

    # --- 1. first-test params --------------------------------------------
    checks["params_1min_150_slots"] = (
        params.window_slots == 150
        and ANCHOR_WINDOW_SLOTS == 150
        and params.window_seconds == 60.0
        and ANCHOR_WINDOW_SECONDS == 60.0
        and abs(params.slots_per_second - 2.5) < 1e-9
        and window_of(149) == 0
        and window_of(150) == 1
        and window_bounds(0) == (0, 149)
        and window_bounds(1) == (150, 299)
        and FIRST_TEST_PARAMS["k"] == 2
        and FIRST_TEST_PARAMS["W_slots"] == 150
        and FIRST_TEST_PARAMS["m"] == 2
    )

    # --- 2. collects only inscribed qwg/cairn/1 posts --------------------
    expected_ignored = 7
    cairn_root_sum = sum(a["cairn_count"] for a in node_a["anchors"])
    noise_absent = all(
        nh not in node_a["replay_at_749"]["covered_post_hashes"]
        for nh in node_a["noise_post_hashes"]
    )
    checks["collects_only_qwg_cairn_1_posts"] = (
        node_a["ignored_post_count"] == expected_ignored
        and node_a["collected_initial"] == 8  # 8 valid inscribed cairns
        and cairn_root_sum == 9  # 8 initial + 1 late rollover cairn
        and noise_absent
        and all(nh not in [r["post_hash"] for r in node_a["records"]] for nh in node_a["noise_post_hashes"])
    )

    # --- 3. anchor record fields + signature -----------------------------
    a0 = node_a["tick0"]["anchor"]
    required_fields = ("slot", "window_id", "merkle_root", "f_version", "signature")
    checks["anchor_record_has_required_fields"] = (
        all(f in a0 for f in required_fields)
        and a0["slot"] == 149
        and a0["window_id"] == 0
        and a0["f_version"] == "f1"
        and a0["cairn_count"] == 2
        and set(ANCHOR_SIGNED_FIELDS).issubset(a0.keys())
        and node_a["anchor_records_valid"]
    )
    node = node_a["_node"]
    memo_tx = node.txs.get(a0["tx_sig"])
    checks["anchor_memo_tx_signed_by_anchor_key"] = (
        verify_anchor_record(a0)["ok"]
        and verify_signature(
            node_a["_key"].pubkey,
            a0["signature"],
            canonical_json({f: a0[f] for f in ANCHOR_SIGNED_FIELDS}),
        )
        and memo_tx is not None
        and memo_tx["window_id"] == 0
        and memo_tx["signature"] == a0["signature"]
        and memo_tx["memo"] == {f: a0[f] for f in ANCHOR_SIGNED_FIELDS}
    )

    # --- 4. finalized slot read from node: finalized vs processed --------
    t0 = node_a["tick0"]
    checks["finalized_slot_read_vs_processed"] = (
        node_a["commitments_initial"]
        == {"processed": 149, "confirmed": 145, "finalized": 140}
        and t0["finalized_slot"] == 140
        and t0["processed_slot"] == 149
        and t0["confirmed_slot"] == 145
        and t0["finalized_slot"] != t0["processed_slot"]
        and node_a["a0_status_processed_before"] == "processed"
        and node_a["a0_status_finalized_before"] is None
        and node_a["a0_status_finalized_after"] == "finalized"
        and node_a["_node"].slot_reads["finalized"] >= 1
    )

    # --- 5. unfinalized anchor not usable until finalized ----------------
    u = node_a["replay_unfinalized_at_149"]
    c = node_a["replay_confirmed_at_149"]
    f = node_a["replay_after_finalize_at_149"]
    checks["unfinalized_anchor_not_usable_until_finalized"] = (
        u["covered_cairn_count"] == 0
        and len(u["unfinalized_anchors"]) == 1
        and u["anchors_usable"] == []
        and c["covered_cairn_count"] == 0
        and len(c["unfinalized_anchors"]) == 1
        and f["covered_cairn_count"] == 2
        and f["unfinalized_anchors"] == []
        and u["manifest_input_hash"] != f["manifest_input_hash"]
    )

    # --- 6. cutoff at slot S ---------------------------------------------
    cutoff_curve = node_a["cutoff_curve"]
    counts = [row["covered_cairn_count"] for row in cutoff_curve]
    hashes = [row["manifest_input_hash"] for row in cutoff_curve]
    checks["cutoff_only_finalized_anchor_at_or_before_S"] = (
        node_a["replay_cutoff_148"]["covered_cairn_count"] == 0
        and len(node_a["replay_cutoff_148"]["after_slot_anchors"]) == 1
        and node_a["replay_at_299"]["covered_cairn_count"] == 5
        and node_a["replay_at_449"]["covered_cairn_count"] == 5  # recovered w2 anchor lands at slot 599
        and node_a["replay_at_599"]["covered_cairn_count"] == 9
        and node_a["replay_at_749"]["covered_cairn_count"] == 9
        and counts == [0, 2, 5, 5, 9, 9, 9]
        and all(counts[i] <= counts[i + 1] for i in range(len(counts) - 1))
        and hashes[0] != hashes[1]
        and hashes[2] != hashes[4]
    )

    # --- 7. late cairn rolls to next window ------------------------------
    checks["late_cairn_rolls_to_next_window"] = (
        node_a["late_window_id"] == 1
        and a0["cairn_count"] == 2
        and node_a["tick1"]["anchor"]["cairn_count"] == 3
        and node_a["late_post_hash"] not in f["covered_post_hashes"]
        and node_a["late_post_hash"] in node_a["replay_at_299"]["covered_post_hashes"]
        and node_a["tick1"]["anchor"]["window_id"] == 1
    )
    details["late_cairn_rollover"] = {
        "window0_cairn_count": a0["cairn_count"],
        "window1_cairn_count": node_a["tick1"]["anchor"]["cairn_count"],
        "late_post_hash": node_a["late_post_hash"],
        "late_anchor_window_id": node_a["late_window_id"],
    }

    # --- 8. missed tick recovery ------------------------------------------
    t2 = node_a["tick2"]
    by_w = {a["window_id"]: a for a in node_a["anchors"]}
    checks["missed_tick_recovery"] = (
        t2["new_windows"] == [2, 3]
        and t2["recovered_windows"] == [2]
        and t2["next_window"] == 4
        and by_w[2]["cairn_count"] == 2
        and by_w[3]["cairn_count"] == 2
        and node_a["replay_at_599"]["covered_cairn_count"] == 9
        and [a["window_id"] for a in node_a["replay_at_599"]["anchors_usable"]] == [0, 1, 2, 3]
    )
    details["missed_tick_recovery"] = {
        "recovered_windows": t2["recovered_windows"],
        "windows": [a["window_id"] for a in node_a["anchors"]],
        "window_cairn_counts": {str(a["window_id"]): a["cairn_count"] for a in node_a["anchors"]},
    }

    # --- 9. empty window anchor -------------------------------------------
    empty = node_a["tick3_empty_anchor"]
    checks["empty_window_anchor"] = (
        empty["window_id"] == 4
        and empty["cairn_count"] == 0
        and empty["merkle_root"] == EMPTY_MERKLE_ROOT
        and verify_anchor_record(empty)["ok"]
        and EMPTY_MERKLE_ROOT != merkle_root([{"a": 1}])
    )

    # --- 10. idempotent one anchor per window / no double anchor ----------
    checks["one_anchor_per_window_idempotent"] = (
        node_a["idempotent_anchor_equal"]
        and node_a["idempotent_again_tick_new"] == 0
        and node_a["idempotent_again_tick_reused"] == 0
        and node_a["tx_count_before_idem"] == node_a["tx_count_after_idem"] == 5
        and node_a["memo_submissions"] == 5
        and node_a["idempotent_replays"] >= 2
    )
    checks["node_rejects_double_anchor"] = (
        node_a["duplicate_rejected"]
        and len(node_a["rejected_double_anchors"]) == 1
        and node_a["rejected_double_anchors"][0]["window_id"] == 0
        and node_a["_node"].snapshot()["tx_count"] == 5
        and sorted(node_a["_node"].memo_by_window) == [0, 1, 2, 3, 4]
    )

    # --- 11. merkle inclusion proofs --------------------------------------
    checks["merkle_inclusion_proofs_verify"] = bool(node_a["all_proofs_verify"]) and (
        node_a["replay_at_749"]["invalid_proofs"] == []
        and node_a["replay_at_749"]["covered_cairn_count"] == 9
    )

    # --- 12. tampered root rejected ---------------------------------------
    tr = tamper
    bad_root_anchor = tr["bad_root_anchor"]
    fixed_root = tr["forged_root"]
    fk = tr["forged_key"]
    fk_pk = tr["forged_key_pk"]
    checks["tampered_root_rejected"] = (
        bad_root_anchor["covered_cairn_count"] == 0
        and len(bad_root_anchor["invalid_anchors"]) == 1
        and bad_root_anchor["invalid_anchors"][0]["reason"] == "bad_signature"
        and fixed_root["covered_cairn_count"] == 0
        and len(fixed_root["invalid_proofs"]) == 3
        and len(fixed_root["anchors_usable"]) == 1
        and fk["covered_cairn_count"] == 0
        and fk["invalid_anchors"][0]["reason"] == "anchor_pubkey_untrusted"
        and fk_pk["covered_cairn_count"] == 0
        and fk_pk["invalid_anchors"][0]["reason"] == "anchor_pubkey_mismatch"
    )

    # --- 13. tampered cairn rejected --------------------------------------
    tc = tr["tampered_cairn"]
    tp = tr["tampered_proof"]
    checks["tampered_cairn_rejected"] = (
        tc["covered_cairn_count"] == 2
        and len(tc["invalid_proofs"]) == 1
        and tc["manifest_input_hash"] != tr["baseline"]["manifest_input_hash"]
        and tp["covered_cairn_count"] == 2
        and len(tp["invalid_proofs"]) == 1
    )

    # --- 14. tampered signature rejected ----------------------------------
    bs = tr["bad_signature"]
    checks["tampered_signature_rejected"] = (
        bs["covered_cairn_count"] == 0
        and len(bs["invalid_anchors"]) == 1
        and bs["invalid_anchors"][0]["reason"] == "bad_signature"
    )

    # --- 15. conflicting double anchor rejected ---------------------------
    cf = tr["conflict"]
    cf_rev = tr["conflict_rev"]
    checks["conflicting_double_anchor_rejected"] = (
        cf["covered_cairn_count"] == 0
        and len(cf["conflicts"]) == 1
        and cf["conflicts"][0]["window_id"] == 0
        and len(cf["conflicts"][0]["merkle_roots"]) == 2
        and cf["anchors_usable"] == []
        and cf_rev["conflicts"] == cf["conflicts"]
        and cf_rev["covered_post_hashes"] == cf["covered_post_hashes"]
        and cf_rev["manifest_input_hash"] == cf["manifest_input_hash"]
    )

    # --- 16. f_version filter ---------------------------------------------
    fv = tr["f_version"]
    checks["f_version_filter"] = (
        fv["covered_cairn_count"] == 0
        and len(fv["invalid_anchors"]) == 1
        and fv["invalid_anchors"][0]["reason"] == "f_version_mismatch"
        and tr["baseline"]["f_version"] == "f1"
        and tr["baseline"]["covered_cairn_count"] == 3
    )

    # --- 17. two nodes recompute identical covered set + manifest input ---
    ra = node_a["replay_at_749"]
    rb = node_b["replay_at_749"]
    records_a = node_a["records"]
    records_b = node_b["records"]
    order_differs = [r["post_hash"] for r in records_a] != [r["post_hash"] for r in records_b]
    same_post_set = sorted(r["post_hash"] for r in records_a) == sorted(
        r["post_hash"] for r in records_b
    )
    two_node_baseline_a = node_a["_baseline_749"]
    checks["two_nodes_identical_covered_set_and_manifest_input"] = (
        order_differs
        and same_post_set
        and node_a["collected_initial"] == node_b["collected_initial"] == 8
        and node_a["ignored_post_count"] == node_b["ignored_post_count"] == 7
        and ra["covered_post_hashes"] == rb["covered_post_hashes"]
        and ra["covered_cairns"] == rb["covered_cairns"]
        and ra["covered_cairn_count"] == 9
        and ra["manifest_input"] == rb["manifest_input"]
        and ra["manifest_input_hash"] == rb["manifest_input_hash"]
        and ra["anchor_roots"] == rb["anchor_roots"]
        and ra["anchors_usable"] == rb["anchors_usable"]
        and ra == rb
        and node_a["anchors"] == node_b["anchors"]
        and node_a["shuffled_replay_identical"]
        and node_b["shuffled_replay_identical"]
        and node_a["replay_no_mutation"]
        and node_b["replay_no_mutation"]
        and two_node_baseline_a == node_b["_baseline_749"]
    )
    details["idempotency"] = {
        "idempotent_anchor_equal": node_a["idempotent_anchor_equal"],
        "tx_count_before_idem": node_a["tx_count_before_idem"],
        "tx_count_after_idem": node_a["tx_count_after_idem"],
        "memo_submissions": node_a["memo_submissions"],
        "idempotent_replays": node_a["idempotent_replays"],
        "again_tick_new_anchors": node_a["idempotent_again_tick_new"],
        "again_tick_reused_anchors": node_a["idempotent_again_tick_reused"],
    }
    details["two_node_replay"] = {
        "nodeA_manifest_input_hash": ra["manifest_input_hash"],
        "nodeB_manifest_input_hash": rb["manifest_input_hash"],
        "covered_cairn_count": ra["covered_cairn_count"],
        "covered_post_hashes": ra["covered_post_hashes"],
        "records_order_differs_between_nodes": order_differs,
        "anchor_tx_sigs": [a["tx_sig"] for a in node_a["anchors"]],
    }

    # --- 18. non-cairn post hashes never covered --------------------------
    checks["non_cairn_posts_never_covered"] = (
        all(nh not in ra["covered_post_hashes"] for nh in node_a["noise_post_hashes"])
        and all(nh not in json.dumps(ra["manifest_input"]) for nh in node_a["noise_post_hashes"])
        and all(v not in json.dumps(ra["manifest_input"]) for v in ("vouch", "tip"))
        and len(node_a["noise_post_hashes"]) == 7
    )

    # --- JSON output -------------------------------------------------------
    all_checks = all(checks.values())
    output = {
        "schema": "qwg/anchor-clock-sim/1",
        "step": "REBUILD v2 step 3 — anchor timer on holo-agave (chi-1)",
        "params": {
            "anchor_window_slots": params.window_slots,
            "anchor_window_seconds": params.window_seconds,
            "slots_per_second": params.slots_per_second,
            "f_version": params.f_version,
            "first_test_params": FIRST_TEST_PARAMS,
        },
        "sim_scope": {
            "windows_simulated": [0, 1, 2, 3, 4],
            "slots_simulated": [149, 299, 599, 749],
            "initial_cairns": 8,
            "late_rollover_cairns": 1,
            "non_cairn_noise_posts": 7,
            "missed_window_tick": 2,
            "nodes": 2,
        },
        "checks": checks,
        "checks_passed": sum(1 for v in checks.values() if v),
        "checks_total": len(checks),
        "all_checks": all_checks,
        "anchors": node_a["anchors_summary"],
        "node": node_a["node_snapshot"],
        "cutoff_curve": node_a["cutoff_curve"],
        "replays": {
            "at_149_unfinalized": node_a["replay_unfinalized_at_149"]["covered_cairn_count"],
            "at_149_confirmed": node_a["replay_confirmed_at_149"]["covered_cairn_count"],
            "at_149_finalized": node_a["replay_after_finalize_at_149"]["covered_cairn_count"],
            "at_299": node_a["replay_at_299"]["covered_cairn_count"],
            "at_449": node_a["replay_at_449"]["covered_cairn_count"],
            "at_599": node_a["replay_at_599"]["covered_cairn_count"],
            "at_749": ra["covered_cairn_count"],
            "manifest_input_hash_at_749": ra["manifest_input_hash"],
        },
        "tamper_checks": {
            "bad_root_invalid_anchors": len(bad_root_anchor["invalid_anchors"]),
            "forged_root_invalid_proofs": len(fixed_root["invalid_proofs"]),
            "tampered_cairn_invalid_proofs": len(tc["invalid_proofs"]),
            "tampered_proof_invalid_proofs": len(tp["invalid_proofs"]),
            "bad_signature_invalid_anchors": len(bs["invalid_anchors"]),
            "conflict_windows": len(cf["conflicts"]),
            "f_version_mismatch_anchors": len(fv["invalid_anchors"]),
            "node_rejected_double_anchors": len(node_a["rejected_double_anchors"]),
        },
        "details": details,
        "notes": [
            "Anchor window defaults are SPEC v4 first-test params: 1 min ~ 150 slots (2.5 slots/s, 400ms/slot).",
            "Only graph posts whose text is one JSON object with exact schema qwg/cairn/1 are collected; old vouches/tips/social text are ignored and never enter a merkle root or manifest input.",
            "An anchor is usable at slot S only if its ed25519 signature verifies under a trusted/anchor pubkey, anchor.slot <= S, anchor is finalized (anchor.slot <= finalized head at S), and anchor.f_version matches the requested f.",
            "Conflicting signed anchors for one window id exclude that window (equivocation); identical duplicate inputs dedupe. The mock Solana node itself refuses a second memo tx for an already-anchored window.",
            "A cairn inscribed after its window's anchor was written stays unanchored and rolls into the next anchor; missed timer ticks are recovered in order (bounded by max_recovery_windows) and older skipped-window cairns roll forward.",
            "Mock node / mock graph only: no live Solana RPC, no live aichat/qwencoin posts, no wallet spend.",
        ],
    }
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(output, indent=2, sort_keys=False) + "\n", encoding="utf-8")

    print(f"wrote {OUT_PATH}")
    for name, ok in checks.items():
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}")
    print(f"all_checks={all_checks} ({output['checks_passed']}/{output['checks_total']})")
    return 0 if all_checks else 1


if __name__ == "__main__":
    raise SystemExit(main())
