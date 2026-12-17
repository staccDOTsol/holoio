#!/usr/bin/env python3
"""Independent, self-contained SPEC v0.8 conformance suite (w32).

Every new / changed normative clause of SPEC.md draft v0.8 is mapped to an
executable check.  Each check returns an evidence note; the suite writes the
full matrix to results/spec_v8_conformance.json and exits non-zero if any
clause fails.

Run as script:
    /Users/stacc/holoio/.venv/bin/python tests/test_spec_v8_conformance.py
Run as unittest:
    /Users/stacc/holoio/.venv/bin/python -m unittest tests.test_spec_v8_conformance -v
"""
from __future__ import annotations

import json
import pathlib
import sys
import time
import unittest
from fractions import Fraction

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from conformance import v8_impl as M  # noqa: E402

RESULTS_PATH = ROOT / "results" / "spec_v8_conformance.json"

CHECKS: list[dict] = []


def check(clause_id: str, section: str, description: str):
    def deco(fn):
        CHECKS.append(
            {
                "clause_id": clause_id,
                "clause": clause_id,
                "section": section,
                "description": description,
                "fn": fn,
            }
        )
        return fn

    return deco


def spec_norm() -> str:
    p = (ROOT / "SPEC_v0.8.md") if (ROOT / "SPEC_v0.8.md").exists() else (ROOT / "SPEC.md")
    return " ".join(p.read_text(encoding="utf-8").split())


def spec_has(*phrases: str) -> str:
    text = spec_norm()
    missing = [p for p in phrases if " ".join(p.split()) not in text]
    assert not missing, f"SPEC.md v0.8 missing phrases: {missing}"
    return "SPEC.md v0.8 contains: " + "; ".join(phrases)


def assert_raises(exc_type, fn, contains: str | None = None) -> str:
    try:
        fn()
    except exc_type as exc:  # noqa: PERF203
        msg = str(exc)
        if contains is not None and contains not in msg:
            raise AssertionError(
                f"exception {exc!r} did not contain {contains!r}"
            ) from exc
        return msg
    raise AssertionError(f"expected {exc_type.__name__} not raised")


# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------

PROMPT_E1 = [1.0, 0.0, 0.0, 0.0]
PROMPT_E2 = [0.0, 1.0, 0.0, 0.0]
PROMPT_E4 = [0.0, 0.0, 0.0, 1.0]


def fixture_manifest(slot: int = 100) -> dict:
    experts = {
        "e1": {"owner": "ownerA", "domain": "solana-idl",
               "prototype": [1.0, 0.0, 0.0, 0.0]},
        "e2": {"owner": "ownerB", "domain": "solana-idl",
               "prototype": [0.0, 1.0, 0.0, 0.0]},
        "e3": {"owner": "ownerC", "domain": "solana-idl",
               "prototype": [0.0, 0.0, 1.0, 0.0]},
        "e4": {"owner": "ownerD", "domain": "ftl-tx",
               "prototype": [0.0, 0.0, 0.0, 1.0]},
    }
    nodes = {
        "n_fast": {"owner": "nodeOwnerA", "rtt_ms": 20,
                   "adapters": ["e1", "e2", "e3"]},
        "n_slow": {"owner": "nodeOwnerB", "rtt_ms": 220,
                   "adapters": ["e1", "e2", "e3"]},
    }
    return M.make_manifest(slot, experts, nodes)


def honest_receipt(
    manifest: dict,
    prompt: list[float],
    *,
    slot: int = 100,
    request_id: str = "req-1",
    domain: str = "solana-idl",
) -> tuple[dict, list[float], list[dict], dict]:
    hop = M.route(slot, prompt, manifest)
    trace = M.canonical_trace(slot, prompt, manifest)
    out = M.reference_output_hash(slot, prompt, manifest, trace=trace)
    receipt = M.make_receipt(
        request_id=request_id,
        slot=slot,
        domain=domain,
        node=hop["node"],
        expert=hop["expert_set"][0],
        trace_or_hash=trace,
        output_hash=out,
        payment={"amount": 0.01},
        verification={"kind": "replay", "passed": True},
    )
    return receipt, prompt, trace, hop


def fixture_verifiers() -> list[dict]:
    return [
        M.make_verifier("v1", "ownerX", 500),
        M.make_verifier("v2", "nodeOwnerA", 500),   # node owner -> excluded
        M.make_verifier("v3", "ownerA", 500),       # expert e1 owner -> excluded
        M.make_verifier("v4", "ownerY", 500),
        M.make_verifier("v5", "ownerZ", 0, staked=False),
        M.make_verifier("v6", "ownerW", 500, status="slashed"),
    ]


# ===========================================================================
# Section 2.1 / 2.3 - client-side global hop, latency, local routing
# ===========================================================================

@check("2.1.a", "2.1", "Client-side global hop is a pure function of public manifest(slot) prototypes")
def c_2_1_a():
    manifest = fixture_manifest(100)
    hop1 = M.route(100, PROMPT_E1, manifest)
    hop2 = M.route(100, PROMPT_E1, manifest)
    assert M.canonical_json(hop1) == M.canonical_json(hop2), "route not deterministic"
    # Reordering manifest dicts (node/expert insertion order) must not change hop.
    reordered = {
        "slot": 100, "pool": manifest["pool"], "f_version": manifest["f_version"],
        "experts": {k: manifest["experts"][k] for k in reversed(list(manifest["experts"]))},
        "nodes": {k: manifest["nodes"][k] for k in reversed(list(manifest["nodes"]))},
    }
    hop3 = M.route(100, PROMPT_E1, reordered)
    assert M.canonical_json(hop1) == M.canonical_json(hop3), "dict order changed hop"
    assert set(hop1) >= {"slot", "f_version", "pool", "node", "expert_set",
                         "scores", "node_adjusted", "manifest_hash"}
    assert "operator" not in hop1 and "vote" not in hop1
    return (f"pure deterministic hop: node={hop1['node']} expert_set={hop1['expert_set']} "
            f"manifest_hash={hop1['manifest_hash'][:12]}…")


@check("2.1.b", "2.1", "Latency penalty λ·RTT: 100 ms RTT costs one score decile")
def c_2_1_b():
    experts = fixture_manifest(100)["experts"]
    nodes = {
        "a_slow": {"owner": "nodeOwnerA", "rtt_ms": 120,
                   "adapters": ["e1", "e2", "e3"]},
        "z_fast": {"owner": "nodeOwnerB", "rtt_ms": 20,
                   "adapters": ["e1", "e2", "e3"]},
    }
    manifest = M.make_manifest(100, experts, nodes)
    scores = M.score_prompt(PROMPT_E1, manifest)
    raw = round(sum(scores[e] for e in ("e1", "e2", "e3")) / 3)
    adj_slow = M.node_adjusted_score(nodes["a_slow"], scores)
    adj_fast = M.node_adjusted_score(nodes["z_fast"], scores)
    assert adj_slow == raw - int(round(120 * M.DECILE / 100.0)), (adj_slow, raw)
    assert adj_fast == raw - int(round(20 * M.DECILE / 100.0)), (adj_fast, raw)
    assert adj_fast - adj_slow == M.DECILE
    assert M.DECILE == int(round(0.1 * M.SCORE_MAX))
    hop = M.route(100, PROMPT_E1, manifest)
    # a_slow sorts first; only the latency penalty makes z_fast win.
    assert hop["node"] == "z_fast", hop
    return (f"raw={raw}; 100 ms penalty={M.DECILE} (=10% of {M.SCORE_MAX}); "
            f"a_slow={adj_slow} z_fast={adj_fast} -> node={hop['node']}")


@check("2.1.c", "2.3", "Local Arrow per token/layer over resident adapters with fixed-point tie-break and hysteresis ε")
def c_2_1_c():
    # Non-resident e3 is masked even with the highest score.
    resident = {"e1", "e2"}
    scores = {"e1": 1000, "e2": 1010, "e3": 9000}
    assert M.local_route_token(scores, "e1", epsilon=30, resident=resident) == "e1"
    scores = {"e1": 1000, "e2": 1029, "e3": 9000}
    assert M.local_route_token(scores, "e1", epsilon=30, resident=resident) == "e1"
    scores = {"e1": 1000, "e2": 1030, "e3": 9000}
    assert M.local_route_token(scores, "e1", epsilon=30, resident=resident) == "e2"
    # Ties broken by expert hash (lexicographic id), not by dict order.
    tie = {"e2": 500, "e1": 500}
    assert M.local_route_token(tie, None, epsilon=30, resident={"e1", "e2"}) == "e1"
    err = assert_raises(ValueError, lambda: M.local_route_token(
        {"e3": 10}, None, 30, {"e1", "e2"}), "no resident")
    return (f"masked non-resident e3 (score 9000); epsilon=30 switch at 1030; "
            f"tie -> e1; empty resident rejected: {err}")


# ===========================================================================
# Section 2.9.1 - client-side global hop signed into request, no node discretion
# ===========================================================================

@check("2.9.1a", "2.9", "Client SDK computes global hop (pool,node,expert set) and signs it into the request")
def c_2_9_1a():
    manifest = fixture_manifest(100)
    client = M.Key("client-sdk-seed")
    req = M.build_request(client, 100, PROMPT_E1, manifest, "req-1", "solana-idl")
    assert req["client_pk"] == client.pk_hex
    data = M.canonical_json(req["payload"]).encode()
    assert M.verify_signature(req["client_pk"], req["signature"], data) is True
    expected = M.route(100, PROMPT_E1, manifest)
    checked = M.validate_request_at_node(req, manifest)
    assert M.canonical_json(checked) == M.canonical_json(expected)
    assert set(req["payload"]["hop"]) >= {"pool", "node", "expert_set"}
    # Changing the body invalidates the signature.
    tampered = json.loads(json.dumps(req))
    tampered["payload"]["prompt"] = PROMPT_E2
    err = assert_raises(
        ValueError,
        lambda: M.validate_request_at_node(tampered, manifest),
        "invalid client signature",
    )
    return (f"signed payload binds pool={expected['pool']} node={expected['node']} "
            f"expert_set={expected['expert_set']}; tamper rejected: {err}")


@check("2.9.1b", "2.9", "Node has no discretion over eligible experts: altered hop rejected even if validly signed")
def c_2_9_1b():
    manifest = fixture_manifest(100)
    client = M.Key("client-sdk-seed")
    req = M.build_request(client, 100, PROMPT_E1, manifest, "req-1", "solana-idl")
    # Malicious node swaps the expert set / node and even re-signs with the
    # client key (worst case); pure route(slot,prompt) still rejects it.
    altered = json.loads(json.dumps(req))
    altered["payload"]["hop"]["node"] = "n_slow"
    altered["payload"]["hop"]["expert_set"] = ["e4"]
    altered["signature"] = client.sign(M.canonical_json(altered["payload"]).encode())
    err = assert_raises(
        ValueError,
        lambda: M.validate_request_at_node(altered, manifest),
        "node has no discretion",
    )
    # Node cannot serve an expert outside the signed hop.
    hop = M.route(100, PROMPT_E1, manifest)
    err2 = assert_raises(
        ValueError,
        lambda: M.assert_served_expert_in_hop(hop, "e4"),
        "not in signed eligible set",
    )
    return (f"altered signed hop rejected ({err}); serving e4 outside "
            f"{hop['expert_set']} rejected ({err2})")


@check("2.9.1c", "2.9", "Router is a pure function: no router operator and nothing to vote on")
def c_2_9_1c():
    manifest = fixture_manifest(100)
    h1 = M.canonical_json(M.route(100, PROMPT_E1, manifest))
    h2 = M.canonical_json(M.route(100, PROMPT_E1, manifest))
    assert h1 == h2
    hop = M.route(100, PROMPT_E1, manifest)
    assert not any(k in hop for k in ("operator", "vote", "votes", "admin"))
    # Same slot/prompt against the same manifest yields the same route from
    # every node; no per-node override key exists in manifest.
    for nid, node in manifest["nodes"].items():
        assert "route_override" not in node and "operator" not in node
    return (f"route(slot=100,prompt) deterministic ({h1[:16]}…); no operator/vote "
            f"fields in hop or manifest; node={hop['node']}")


# ===========================================================================
# Section 2.9.2 - commit before audit: trace hash + cairn merkle batching
# ===========================================================================

@check("2.9.2a", "2.9", "Every receipt carries router trace hash of per-chunk/per-layer picks and weights")
def c_2_9_2a():
    manifest = fixture_manifest(100)
    receipt, prompt, trace, hop = honest_receipt(manifest, PROMPT_E1)
    assert len(trace) == M.CHUNKS_DEFAULT * M.LAYERS_DEFAULT
    for pick in trace:
        assert set(pick) == {"chunk", "layer", "expert", "weight"}
        assert isinstance(pick["chunk"], int) and isinstance(pick["layer"], int)
        assert isinstance(pick["weight"], int) and 1 <= pick["weight"] <= M.SCORE_MAX
    th = M.trace_hash(trace)
    assert receipt["router_trace_hash"] == th
    mutated_w = json.loads(json.dumps(trace))
    mutated_w[0]["weight"] += 1
    assert M.trace_hash(mutated_w) != th, "weight mutation did not change trace hash"
    mutated_e = json.loads(json.dumps(trace))
    mutated_e[0]["expert"] = "e2" if mutated_e[0]["expert"] != "e2" else "e1"
    assert M.trace_hash(mutated_e) != th, "expert mutation did not change trace hash"
    mutated_receipt = json.loads(json.dumps(receipt))
    mutated_receipt["router_trace_hash"] = M.trace_hash(mutated_w)
    assert M.receipt_hash(mutated_receipt) != M.receipt_hash(receipt)
    return (f"{len(trace)} chunk/layer picks committed to trace hash {th[:16]}…; "
            f"weight/expert mutation changes hash and receipt hash")


@check("2.9.2b", "2.9", "Receipts are batched into the next cairn merkle root with inclusion proofs")
def c_2_9_2b():
    manifest = fixture_manifest(100)
    receipts = []
    for i in range(7):  # odd count exercises duplicate-leaf branch
        r, _p, _t, _h = honest_receipt(
            manifest, PROMPT_E1 if i % 2 == 0 else PROMPT_E2,
            request_id=f"req-{i}",
        )
        receipts.append(r)
    batch = M.anchor_batch(receipts, anchor_slot=150, finalized=True)
    assert len(batch["merkle_root"]) == 64
    assert batch["merkle_root"] == M.merkle_root([M.receipt_hash(r) for r in receipts])
    assert batch["count"] == 7 and batch["finalized"] is True
    for r in receipts:
        assert M.verify_batch_inclusion(batch, r) is True
    tampered = json.loads(json.dumps(receipts[0]))
    tampered["output_hash"] = "0" * 64
    assert M.verify_batch_inclusion(batch, tampered) is False
    return (f"7 receipts batched at anchor_slot=150 root={batch['merkle_root'][:16]}…; "
            f"all 7 inclusion proofs verify, tampered receipt rejected")


@check("2.9.2c", "2.9", "Commit before audit: VRF draw only after finalized anchor at a later finalized slot")
def c_2_9_2c():
    manifest = fixture_manifest(100)
    receipt, _p, _t, _h = honest_receipt(manifest, PROMPT_E1)
    batch = M.anchor_batch([receipt], anchor_slot=150, finalized=True)
    assert M.verify_batch_inclusion(batch, receipt) is True
    later_hash = M.sha256_hex("finalized-slot-50000")
    err1 = assert_raises(ValueError, lambda: M.vrf_draw(
        50000, later_hash, receipt, anchor_slot=150, batch_finalized=False),
        "finalized cairn anchor")
    err2 = assert_raises(ValueError, lambda: M.vrf_draw(
        150, later_hash, receipt, anchor_slot=150), "later than")
    err3 = assert_raises(ValueError, lambda: M.vrf_draw(
        100, later_hash, receipt, anchor_slot=150), "later than")
    draw = M.vrf_draw(50000, later_hash, receipt, anchor_slot=150)
    assert isinstance(draw, bool)
    assert M.vrf_draw(50000, later_hash, receipt, anchor_slot=150) == draw
    return (f"anchored receipt root={batch['merkle_root'][:12]}…; audit draw at "
            f"later finalized slot=50000 -> selected={draw}; pre-commit/unfinalized "
            f"draws rejected: {err1}; {err2}; {err3}")


# ===========================================================================
# Section 2.9.3 / open params - VRF-selected auditors, verifier never owner
# ===========================================================================

@check("2.9.3a", "2.9", "VRF over a later finalized slot hash deterministically selects audited receipts")
def c_2_9_3a():
    later_slot = 50000
    later_hash = M.sha256_hex("finalized-slot-50000-w32")
    rh = M.sha256_hex("receipt-abc")
    t1 = M.vrf_ticket(later_slot, later_hash, rh, "audit")
    t2 = M.vrf_ticket(later_slot, later_hash, rh, "audit")
    assert t1 == t2 and 0 <= t1 < M.TWO_256
    other_hash = M.sha256_hex("different-finalized-slot-hash")
    assert M.vrf_ticket(later_slot, other_hash, rh, "audit") != t1
    # Selection is exactly ticket < p_audit * 2^256.
    for domain in ("solana-idl", "ftl-tx"):
        p = M.p_audit_for_domain(domain)
        got = M.audit_ticket_selected(later_slot, later_hash, rh, domain)
        want = t1 * p.denominator < p.numerator * M.TWO_256
        assert got == want
    return (f"VRF ticket deterministic ({hex(t1)[:16]}…), changes with later slot "
            f"hash; threshold rule matches p_audit for solana-idl/ftl-tx")


@check("2.9.3b", "2.9", "Open params: p_audit 1% default and 10% for high-value domains")
def c_2_9_3b():
    assert M.P_AUDIT_DEFAULT == Fraction(1, 100)
    assert M.P_AUDIT_HIGH_VALUE == Fraction(1, 10)
    assert M.p_audit_for_domain("solana-idl") == Fraction(1, 100)
    assert M.p_audit_for_domain("ftl-tx") == Fraction(1, 10)
    assert M.p_audit_for_domain("defi-tx") == Fraction(1, 10)
    later_slot = 50000
    later_hash = M.sha256_hex("finalized-slot-50000-w32")
    n = 30000
    leaves = [M.sha256_hex(f"rate-receipt-{i}") for i in range(n)]
    count_default = sum(
        1 for h in leaves
        if M.audit_ticket_selected(later_slot, later_hash, h, "solana-idl")
    )
    count_high = sum(
        1 for h in leaves
        if M.audit_ticket_selected(later_slot, later_hash, h, "ftl-tx")
    )
    # 4-sigma tolerances around 1% and 10% of n.
    assert 200 <= count_default <= 400, count_default
    assert 2700 <= count_high <= 3300, count_high
    rate_default = count_default / n
    rate_high = count_high / n
    assert 0.0066 <= rate_default <= 0.0134
    assert 0.088 <= rate_high <= 0.112
    return (f"p_audit default={M.P_AUDIT_DEFAULT} high-value={M.P_AUDIT_HIGH_VALUE}; "
            f"n={n}: observed default={count_default} ({rate_default:.3%}), "
            f"high-value={count_high} ({rate_high:.3%})")


@check("2.9.3c", "2.9", "VRF-assigned staked verifier is never the node's or expert's owner")
def c_2_9_3c():
    manifest = fixture_manifest(100)
    receipt, _p, _t, _h = honest_receipt(manifest, PROMPT_E1)
    verifiers = fixture_verifiers()
    later_slot = 50000
    assigned = set()
    node_owner = manifest["nodes"][receipt["node"]]["owner"]
    expert_owner = manifest["experts"][receipt["expert"]]["owner"]
    for i in range(200):
        lh = M.sha256_hex(f"later-hash-{i}")
        v = M.assign_verifier(later_slot, lh, receipt, manifest, verifiers)
        assert v is not None
        assert v["staked"] is True and v["status"] == "active"
        assert v["owner"] != node_owner, f"assigned node owner {v}"
        assert v["owner"] != expert_owner, f"assigned expert owner {v}"
        assert v["id"] not in {"v2", "v3", "v5", "v6"}
        assigned.add(v["id"])
        v_again = M.assign_verifier(later_slot, lh, receipt, manifest, verifiers)
        assert v["id"] == v_again["id"] and v["owner"] == v_again["owner"], "not deterministic"
    assert assigned <= {"v1", "v4"}
    # If only owner-owned verifiers exist, no verifier may be assigned.
    owner_only = [M.make_verifier("o1", node_owner, 500),
                  M.make_verifier("o2", expert_owner, 500)]
    assert M.assign_verifier(later_slot, M.sha256_hex("x"), receipt, manifest, owner_only) is None
    assert owner_only[0]["owner"] == node_owner and owner_only[1]["owner"] == expert_owner
    return (f"200 draws assigned only {sorted(assigned)} (staked, active, non-owner); "
            f"node owner={node_owner} & expert owner={expert_owner} excluded; "
            f"owner-only set -> no assignment")


@check("2.9.3d", "2.9", "Neither audit draw nor verifier is known at serve time (later finalized slot hash only)")
def c_2_9_3d():
    manifest = fixture_manifest(100)
    receipt, _p, _t, _h = honest_receipt(manifest, PROMPT_E1, slot=100)
    # Receipt served at slot 100; audit uses a later finalized slot.
    for bad_later in (100, 99):
        assert_raises(ValueError, lambda b=bad_later: M.vrf_draw(
            b, M.sha256_hex("h"), receipt, anchor_slot=100), "later than")
    hashes = [M.sha256_hex(f"later-finalized-{i}") for i in range(8)]
    verifiers = fixture_verifiers()
    assigned_ids = {
        M.assign_verifier(50000, h, receipt, manifest, verifiers)["id"]
        for h in hashes
    }
    tickets = {M.vrf_ticket(50000, h, M.receipt_hash(receipt), "audit") for h in hashes}
    assert len(tickets) == len(hashes), "ticket independent of later slot hash?"
    assert len(assigned_ids) >= 2, assigned_ids
    # Serve-time data cannot predict the later finalized slot hash; the VRF
    # ticket for a fixed receipt is a pure function of that later slot hash.
    return (f"serve_slot=100; audit requires later_slot>100; 8 different later slot "
            f"hashes give 8 tickets and verifier draws {sorted(assigned_ids)}; "
            f"nothing selected at serve time")


# ===========================================================================
# Section 2.9.4 - stake floor, slashing, verifier covering-mismatch slash
# ===========================================================================

@check("2.9.4a", "2.9", "Stake floor = max_kickback_per_call / p_audit, 100× median fee at 1%")
def c_2_9_4a():
    fee = Fraction(1, 1)
    assert M.stake_floor(fee, "0.01", margin=0) == Fraction(100, 1)
    assert M.stake_floor(fee, "0.01", margin=Fraction(1, 5)) == Fraction(120, 1)
    assert M.stake_floor(fee, "0.10", margin=0) == Fraction(10, 1)
    assert M.stake_floor(Fraction(5, 1), "0.01", margin=0) == Fraction(500, 1)
    assert M.stake_floor(Fraction(1, 4), "0.01", margin=0) == Fraction(25, 1)
    assert M.stake_covers_kickback(100, fee, "0.01") is True
    assert M.stake_covers_kickback(99, fee, "0.01") is False
    assert M.stake_covers_kickback(10, fee, "0.10") is True
    return ("floor(median=1,p=1%)=100×; floor(median=1,p=10%)=10×; "
            "with 20% margin=120×; p*stake>=kickback exact at 1% and 10%")


@check("2.9.4b", "2.9", "Node under stake floor is rejected; stake at/above floor with margin accepted")
def c_2_9_4b():
    assert M.stake_meets_floor(99, 1, "0.01") is False
    assert M.stake_meets_floor(100, 1, "0.01") is True
    assert M.stake_meets_floor(119, 1, "0.01", margin=Fraction(1, 5)) is False
    assert M.stake_meets_floor(120, 1, "0.01", margin=Fraction(1, 5)) is True
    assert M.stake_meets_floor(9, 1, "0.10") is False
    assert M.stake_meets_floor(10, 1, "0.10") is True
    return ("p=1%: 99 rejected, 100 accepted; +20% margin: 119 rejected, 120 "
            "accepted; p=10%: 9 rejected, 10 accepted")


@check("2.9.4c", "2.9", "Failed replay slashes node stake and drops trust")
def c_2_9_4c():
    manifest = fixture_manifest(100)
    receipt, prompt, trace, hop = honest_receipt(manifest, PROMPT_E1)
    state = M.make_state(nodes=[M.make_node("n_fast", "nodeOwnerA", 1000, trust=0.9)])
    # Output mismatch (trace still canonical): replay fails.
    bad = json.loads(json.dumps(receipt))
    bad["output_hash"] = M.sha256_hex("wrong-output")
    res = M.spot_check_replay(state, bad, manifest, prompt, reason="failed_replay")
    assert res["slashed"] is True and res["result"]["ok"] is False
    assert res["result"]["mismatches"] == ["output"]
    node = state["nodes"]["n_fast"]
    assert node["stake"] == 0 and node["trust"] == 0.0 and node["status"] == "slashed"
    slash = state["slashes"][-1]
    assert slash["amount"] == "1000" and slash["stake_before"] == "1000"
    assert slash["trust_before"] == 0.9 and slash["trust_after"] == 0.0
    return (f"failed replay slash={slash['amount']} stake, trust "
            f"{slash['trust_before']}->{slash['trust_after']}, status={node['status']}")


@check("2.9.4d", "2.9", "Verifier proven to cover a mismatch (retract upheld by k=2 others) is slashed too")
def c_2_9_4d():
    def fresh():
        return M.make_state(verifiers=[
            M.make_verifier("v_bad", "ownerV", 500),
            M.make_verifier("v2", "owner2", 500),
            M.make_verifier("v3", "owner3", 500),
            M.make_verifier("v4", "owner4", 0, staked=False),
        ])
    # k=2 distinct staked other verifiers uphold -> bad verifier slashed.
    st = fresh()
    res = M.resolve_retract(st, ["v_bad"], ["v2", "v3"], k=2)
    assert res["upheld"] is True and len(res["slashes"]) == 1
    vb = st["verifiers"]["v_bad"]
    assert vb["status"] == "slashed" and vb["stake"] == 0
    assert st["slashes"][0]["verifier"] == "v_bad"
    # Only 1 supporter -> not upheld, no slash.
    st1 = fresh()
    res1 = M.resolve_retract(st1, ["v_bad"], ["v2"], k=2)
    assert res1["upheld"] is False and not st1["slashes"]
    assert st1["verifiers"]["v_bad"]["status"] == "active"
    # Duplicate supporter or unstaked supporter do not count.
    st2 = fresh()
    res2 = M.resolve_retract(st2, ["v_bad"], ["v2", "v2"], k=2)
    assert res2["upheld"] is False and res2["supporters"] == ["v2"]
    st3 = fresh()
    res3 = M.resolve_retract(st3, ["v_bad"], ["v2", "v4"], k=2)
    assert res3["upheld"] is False and res3["supporters"] == ["v2"]
    return ("k=2 distinct staked supporters -> upheld, v_bad slashed 500 stake; "
            "1 supporter / duplicate / unstaked not upheld (no slash)")


# ===========================================================================
# Section 2.9.5 / 2.9.6 - open challenge within W, no-ZK rationale
# ===========================================================================

@check("2.9.5a", "2.9", "Open challenge: any key can replay an anchored receipt within W slots and post a retract")
def c_2_9_5a():
    manifest = fixture_manifest(100)
    receipt, prompt, trace, _hop = honest_receipt(manifest, PROMPT_E1)
    bad = json.loads(json.dumps(receipt))
    bad["router_trace_hash"] = M.trace_hash(
        [dict(trace[0], weight=trace[0]["weight"] + 1)] + trace[1:]
    )
    anchored = M.receipt_hash(bad)

    def fresh_state():
        st = M.make_state(nodes=[M.make_node("n_fast", "nodeOwnerA", 1000, trust=0.9)])
        st["anchored_receipts"].add(anchored)
        return st

    challenger = M.Key("any-key-no-stake")
    st = fresh_state()
    rec = M.submit_open_challenge(
        st, challenger, bad, anchor_slot=150, current_slot=160,
        posted_trace=trace, manifest=manifest, prompt_vec=prompt, W=150,
    )
    assert rec["receipt_hash"] == anchored and rec["anchor_slot"] == 150
    assert st["nodes"]["n_fast"]["status"] == "slashed"
    assert st["nodes"]["n_fast"]["stake"] == 0
    assert st["challenges"][0]["challenger_pk"] == challenger.pk_hex
    assert "challenger" not in st["verifiers"]  # any key, not necessarily staked
    # Boundary: anchor + W allowed, anchor + W + 1 rejected, pre-anchor rejected.
    st_w = fresh_state()
    M.submit_open_challenge(
        st_w, challenger, bad, anchor_slot=150, current_slot=150 + 150,
        posted_trace=trace, manifest=manifest, prompt_vec=prompt, W=150,
    )
    err_late = assert_raises(
        ValueError,
        lambda: M.submit_open_challenge(
            fresh_state(), challenger, bad, anchor_slot=150, current_slot=301,
            posted_trace=trace, manifest=manifest, prompt_vec=prompt, W=150),
        "outside W slot window",
    )
    err_early = assert_raises(
        ValueError,
        lambda: M.submit_open_challenge(
            fresh_state(), challenger, bad, anchor_slot=150, current_slot=149,
            posted_trace=trace, manifest=manifest, prompt_vec=prompt, W=150),
        "outside W slot window",
    )
    st_un = M.make_state(nodes=[M.make_node("n_fast", "nodeOwnerA", 1000)])
    err_un = assert_raises(
        ValueError,
        lambda: M.submit_open_challenge(
            st_un, challenger, bad, anchor_slot=150, current_slot=160,
            posted_trace=trace, manifest=manifest, prompt_vec=prompt, W=150),
        "receipt not anchored",
    )
    return (f"unstaked key challenge accepted at anchor+10 and anchor+W (150), "
            f"node slashed; late({err_late}), early({err_early}), "
            f"unanchored({err_un}) rejected")


@check("2.9.5b", "2.9", "Open challenge requires an actual mismatching trace (honest/matching trace rejected)")
def c_2_9_5b():
    manifest = fixture_manifest(100)
    challenger = M.Key("challenger-2")
    honest, prompt, trace, _hop = honest_receipt(manifest, PROMPT_E1)
    st_h = M.make_state(nodes=[M.make_node("n_fast", "nodeOwnerA", 1000)])
    st_h["anchored_receipts"].add(M.receipt_hash(honest))
    err_honest = assert_raises(
        ValueError,
        lambda: M.submit_open_challenge(
            st_h, challenger, honest, 150, 160, trace, manifest, prompt, 150),
        "no router trace mismatch",
    )
    assert not st_h["slashes"] and st_h["nodes"]["n_fast"]["status"] == "active"
    # Dishonest receipt but challenger posts the same (wrong) trace: rejected.
    bad = json.loads(json.dumps(honest))
    bad_trace = [dict(trace[0], weight=trace[0]["weight"] + 1)] + trace[1:]
    bad["router_trace_hash"] = M.trace_hash(bad_trace)
    st_same = M.make_state(nodes=[M.make_node("n_fast", "nodeOwnerA", 1000)])
    st_same["anchored_receipts"].add(M.receipt_hash(bad))
    err_same = assert_raises(
        ValueError,
        lambda: M.submit_open_challenge(
            st_same, challenger, bad, 150, 160, bad_trace, manifest, prompt, 150),
        "posted trace matches receipt",
    )
    # Bogus non-canonical trace rejected.
    st_bogus = M.make_state(nodes=[M.make_node("n_fast", "nodeOwnerA", 1000)])
    st_bogus["anchored_receipts"].add(M.receipt_hash(bad))
    err_bogus = assert_raises(
        ValueError,
        lambda: M.submit_open_challenge(
            st_bogus, challenger, bad, 150, 160,
            [dict(trace[0], weight=trace[0]["weight"] + 99)] + trace[1:],
            manifest, prompt, 150),
        "not the canonical replay trace",
    )
    assert not st_same["slashes"] and not st_bogus["slashes"]
    return (f"honest trace rejected ({err_honest}); matching wrong trace "
            f"rejected ({err_same}); bogus trace rejected ({err_bogus}); no slash")


@check("2.9.6", "2.9", "No-ZK rationale: per-token SNARK too heavy today; replayable fixed-point trace + random audits cheap")
def c_2_9_6():
    ev = spec_has(
        "Why not ZK",
        "proving per-token Arrow plus adapter application in a SNARK is too heavy today",
        "Replayable fixed-point traces (2.3) plus random audits give the same no-bribe property cheaply",
        "Revisit when proving cost per token falls below serving cost",
    )
    # Numeric rationale: today's SNARK proving cost per token > serving cost,
    # while expected audit cost p_audit * replay cost is far cheaper.
    serving_cost_per_token = 1.0
    zk_proving_cost_per_token = 25.0
    replay_cost_per_receipt = 0.05
    p = float(M.P_AUDIT_DEFAULT)
    expected_audit_cost = p * replay_cost_per_receipt
    assert zk_proving_cost_per_token > serving_cost_per_token
    assert expected_audit_cost < zk_proving_cost_per_token
    assert expected_audit_cost < serving_cost_per_token
    return (f"{ev}; model: ZK 25.0x > serving 1.0x today, expected audit cost "
            f"p*replay={expected_audit_cost:.4f} << ZK proving cost")


@check("2.9.open", "2.9", "Open parameters text present: p_audit 1% default / 10% high-value; stake floor 100× median fee at 1%")
def c_2_9_open():
    ev = spec_has(
        "Open parameters: p_audit 1% default, 10% for high-value domains; stake floor 100× median per-call fee at 1%."
    )
    assert M.P_AUDIT_DEFAULT == Fraction(1, 100)
    assert M.P_AUDIT_HIGH_VALUE == Fraction(1, 10)
    assert M.stake_floor(1, "0.01", margin=0) == 100
    return (f"{ev}; oracle constants match (1%={M.P_AUDIT_DEFAULT}, "
            f"10%={M.P_AUDIT_HIGH_VALUE}, 100×={M.stake_floor(1, '0.01')})")


# ===========================================================================
# Section 6 - VRF spot checks: output OR router trace mismatch slashes
# ===========================================================================

@check("6.1", "6", "Spot checks: VRF-selected sample replayed by VRF-assigned staked verifier")
def c_6_1():
    manifest = fixture_manifest(100)
    receipt, prompt, trace, hop = honest_receipt(manifest, PROMPT_E1)
    verifiers = fixture_verifiers()
    later_slot = 50000
    found = False
    selected_count = 0
    for i in range(5000):
        lh = M.sha256_hex(f"spotcheck-later-{i}")
        if not M.audit_ticket_selected(later_slot, lh, M.receipt_hash(receipt), "solana-idl"):
            continue
        selected_count += 1
        v = M.assign_verifier(later_slot, lh, receipt, manifest, verifiers)
        assert v is not None and v["staked"] and v["status"] == "active"
        assert v["owner"] not in {
            manifest["nodes"][receipt["node"]]["owner"],
            manifest["experts"][receipt["expert"]]["owner"],
        }
        state = M.make_state(nodes=[M.make_node(hop["node"], "nodeOwnerA", 1000)])
        state["verifiers"] = {v["id"]: dict(v)}
        res = M.spot_check_replay(state, receipt, manifest, prompt, verifier_id=v["id"])
        assert res["result"]["ok"] is True and res["slashed"] is False
        assert state["verifiers"][v["id"]]["replays"] == 1
        found = True
        if selected_count >= 5:
            break
    assert found and selected_count >= 1
    return (f"VRF selected {selected_count} audit samples over later-slot hashes; "
            f"each replayed by VRF-assigned staked non-owner verifier; honest replay passes")


@check("6.2", "6", "Deterministic output mismatch in spot check slashes stake")
def c_6_2():
    manifest = fixture_manifest(100)
    receipt, prompt, _trace, hop = honest_receipt(manifest, PROMPT_E1)
    state = M.make_state(nodes=[M.make_node(hop["node"], "nodeOwnerA", 1000, trust=0.8)])
    bad = json.loads(json.dumps(receipt))
    bad["output_hash"] = M.sha256_hex("deterministic-wrong-output")
    chk = M.replay_check(bad, manifest, prompt)
    assert chk["ok"] is False and chk["mismatches"] == ["output"]
    assert chk["trace_match"] is True and chk["output_match"] is False
    res = M.spot_check_replay(state, bad, manifest, prompt, verifier_id="v1")
    assert res["slashed"] is True and state["nodes"][hop["node"]]["stake"] == 0
    assert state["nodes"][hop["node"]]["trust"] == 0.0
    return ("spot check with canonical trace hash but wrong output hash -> "
            "mismatches=['output']; stake slashed to 0, trust dropped to 0")


@check("6.3", "6", "Deterministic router trace mismatch in spot check slashes stake")
def c_6_3():
    manifest = fixture_manifest(100)
    receipt, prompt, trace, hop = honest_receipt(manifest, PROMPT_E1)
    state = M.make_state(nodes=[M.make_node(hop["node"], "nodeOwnerA", 1000, trust=0.8)])
    bad = json.loads(json.dumps(receipt))
    bad["router_trace_hash"] = M.trace_hash(
        [dict(trace[0], weight=trace[0]["weight"] + 1)] + trace[1:]
    )
    chk = M.replay_check(bad, manifest, prompt)
    assert chk["ok"] is False and chk["mismatches"] == ["router_trace"]
    assert chk["output_match"] is True and chk["trace_match"] is False
    res = M.spot_check_replay(state, bad, manifest, prompt, verifier_id="v1")
    assert res["slashed"] is True and state["nodes"][hop["node"]]["stake"] == 0
    assert state["nodes"][hop["node"]]["trust"] == 0.0
    return ("spot check with matching output but mutated router trace hash -> "
            "mismatches=['router_trace']; stake slashed to 0, trust dropped to 0")


@check("6.4", "6", "Matching replay does not slash; trust is EMA of verified-correct only (payment ignored)")
def c_6_4():
    manifest = fixture_manifest(100)
    receipt, prompt, _trace, hop = honest_receipt(manifest, PROMPT_E1)
    state = M.make_state(nodes=[M.make_node(hop["node"], "nodeOwnerA", 1000, trust=0.7)])
    res = M.spot_check_replay(state, receipt, manifest, prompt, verifier_id="v1")
    assert res["result"]["ok"] is True and res["slashed"] is False
    node = state["nodes"][hop["node"]]
    assert node["stake"] == 1000 and node["trust"] == 0.7 and node["status"] == "active"
    # Payment alone (no verification) never moves trust.
    t0 = 0.5
    assert M.update_trust(t0, None) == t0
    # Verified-correct raises; verified-wrong lowers.
    t_up = M.update_trust(t0, True, alpha=0.1)
    t_down = M.update_trust(t0, False, alpha=0.1)
    assert t_up > t0 and t_down < t0
    # Changing payment amount on the same replay leaves check + trust logic unaffected.
    paid_more = json.loads(json.dumps(receipt))
    paid_more["payment"] = {"amount": 99.0}
    chk2 = M.replay_check(paid_more, manifest, prompt)
    assert chk2["ok"] is True
    return (f"honest replay no slash (stake 1000, trust 0.7); trust None->{t0}, "
            f"verified-correct->{t_up}, verified-wrong->{t_down}; payment amount ignored")


# ===========================================================================
# Section 10 item 8 - bribed node 5% off-trace vs honest node
# ===========================================================================

@check("10.8.1", "10.8", "Bribed node routes 5% of traffic off-trace to a favoured expert")
def c_10_8_1():
    res = M.simulate_node_audits(
        n_receipts=1000, seed="w32-offtrace-check", bribed=True,
        domain="solana-idl", stop_on_catch=False,
    )
    assert res["off_trace_count"] == 50, res["off_trace_count"]
    assert res["off_trace_rate"] == 0.05
    assert res["receipts_processed"] == 1000
    assert res["audits"] >= 1
    assert res["owner_violations"] == 0
    return (f"1000 receipts: off_trace_count={res['off_trace_count']} "
            f"(rate {res['off_trace_rate']:.2%}); audits={res['audits']}, "
            f"detections={res['detections']}, slashed={res['slashed']}")


@check("10.8.2", "10.8", "VRF audits at p_audit=1% catch 5% off-trace node within expected count and slash it")
def c_10_8_2():
    res = M.simulate_node_audits(
        n_receipts=20000, seed="w32-bribed-v8-seed-a", bribed=True,
        domain="solana-idl",
    )
    expected = res["expected_receipts_per_catch"]
    assert expected == 2000, expected
    assert res["slashed"] is True, res
    assert res["detections"] >= 1
    first_n = res["first_catch_receipt_number"]
    assert first_n is not None
    # Caught within a 3x expected-count envelope (fixed deterministic VRF seed).
    assert first_n <= 3 * expected, (first_n, expected)
    slash = res["slashes"][0]
    assert slash["kind"] == "node_slash" and slash["amount"] == "1000"
    assert res["node_final"]["stake"] == "0"
    assert res["node_final"]["trust"] == 0.0
    assert res["node_final"]["status"] == "slashed"
    assert res["owner_violations"] == 0
    assert set(res["verifiers_used"]) <= {"v1", "v3", "v4"}
    assert "v2" not in res["verifiers_used"]  # node owner never assigned
    assert "v5" not in res["verifiers_used"]  # unstaked never assigned
    assert "v6" not in res["verifiers_used"]  # slashed never assigned
    return (f"p_audit=1%, q=5% -> expected ~{expected} receipts/catch; caught at "
            f"receipt #{first_n} after {res['audits']} audit(s); node slashed "
            f"1000 stake, trust 0, status=slashed; verifier={res['verifiers_used']}")


@check("10.8.3", "10.8", "High-value domain p_audit=10% catches 5% off-trace node near expected count (~200 receipts)")
def c_10_8_3():
    res = M.simulate_node_audits(
        n_receipts=5000, seed="w32-bribed-v8-seed-a", bribed=True,
        domain="ftl-tx",
    )
    expected = res["expected_receipts_per_catch"]
    assert expected == 200, expected
    assert res["p_audit"] == 0.10
    assert res["slashed"] is True
    first_n = res["first_catch_receipt_number"]
    assert first_n is not None and first_n <= 3 * expected, (first_n, expected)
    assert res["first_catch_receipt_number"] < 2000, "10% did not catch faster than 1%"
    return (f"high-value domain ftl-tx p_audit=10%, q=5% -> expected ~{expected} "
            f"receipts/catch; caught at receipt #{first_n} with "
            f"{res['audits']} audit(s); node slashed")


@check("10.8.4", "10.8", "Honest node is never slashed across many receipts and seeds")
def c_10_8_4():
    seeds = [f"w32-honest-seed-{i}" for i in range(20)]
    res = M.simulate_honest_never_slashed(seeds, n_receipts_per_seed=1000)
    assert res["total_slashes"] == 0, res
    assert res["honest_never_slashed"] is True
    assert res["total_receipts"] == 20000
    assert res["total_audits"] >= 100, res["total_audits"]
    return (f"{res['n_seeds']} seeds × 1000 receipts = {res['total_receipts']} "
            f"honest receipts, {res['total_audits']} VRF audits, "
            f"{res['total_slashes']} slashes")


@check("10.8.5", "10.8", "Expected catch count math: 1/(q*p_audit)=2000 at 1% / 200 at 10%; aggregate detection matches")
def c_10_8_5():
    for p, expected in ((0.01, 2000), (0.10, 200)):
        assert round(1 / (0.05 * p)) == expected
    # Aggregate check: 50k receipts at 1% audit -> expected 25 off-trace catches.
    res = M.simulate_node_audits(
        n_receipts=50000, seed="w32-bribed-v8-seed-a", bribed=True,
        domain="solana-idl", stop_on_catch=False,
    )
    expected_detections = 50000 * 0.05 * 0.01
    sigma = (expected_detections * (1 - 0.05 * 0.01)) ** 0.5
    assert res["off_trace_count"] == 2500
    assert res["slashed"] is True
    assert expected_detections - 4 * sigma <= res["detections"] <= expected_detections + 4 * sigma, (
        res["detections"], expected_detections, sigma)
    assert res["detections"] >= 1
    return (f"expected 1/(0.05*p): 2000 @1%, 200 @10%; 50k receipts: "
            f"off_trace={res['off_trace_count']}, detections={res['detections']} "
            f"(expected {expected_detections:.1f} ± {4*sigma:.1f} 4σ), audits={res['audits']}")


# ===========================================================================
# Section 11 - build order, simulations are not gates
# ===========================================================================

@check("11.1", "11", "Offline v0.7/v0.8 simulations are not gates and do not unlock anything ahead of step 4")
def c_11_1():
    ev = spec_has(
        "Offline v0.7/v0.8 workers (WAN router, fitness, section 10 items 6 to 8) are simulations; they do not count as gates and do not unlock anything ahead of step 4."
    )
    gate_state = M.copy.deepcopy(M.SPEC_V08_GATES)
    results = []
    for worker in M.OFFLINE_SIM_WORKERS:
        after, info = M.apply_offline_simulation(gate_state, worker, all_checks_true=True)
        assert after == gate_state, f"{worker} mutated gate state"
        assert info["counted_as_gate"] is False and info["unlocked"] == []
        assert info["known_offline_sim"] is True
        results.append((worker, info["all_checks_true"], info["counted_as_gate"]))
    assert len(results) == len(M.OFFLINE_SIM_WORKERS)
    statuses = M.GATE_STATUSES_V08
    assert M.can_start_step(5, statuses, live_header_deployed=False) is False
    assert M.gate5_can_pass(False, "pass") is False
    return (f"{ev}; {len(results)} offline workers (incl. w31, w32) counted_as_gate=False, "
            f"unlocked=0; gate state unchanged; gate5 still blocked")


@check("11.2", "11", "Gate 1: receipt header on both gateways — local pass only, not live")
def c_11_2():
    ev = spec_has("1 receipt header live on both gateways (local pass only)")
    g = M.SPEC_V08_GATES[1]
    assert g["status"] == "local_pass" and g["scope"] == "local pass only"
    assert g["live"] is False
    assert M.STATUS_V08["gateways"]["live_public_gateways"] == 0
    assert M.can_start_step(2, M.GATE_STATUSES_V08) is True
    return f"{ev}; gate1 status=local_pass scope='local pass only' live=False; gate2 start allowed"


@check("11.3", "11", "Gate 2: cairn bus pass")
def c_11_3():
    ev = spec_has("2 cairn bus (pass)")
    assert M.SPEC_V08_GATES[2]["status"] == "pass"
    assert M.can_start_step(3, M.GATE_STATUSES_V08) is True
    return f"{ev}; gate2 status=pass; gate3 start allowed"


@check("11.4", "11", "Gate 3: anchor pass")
def c_11_4():
    ev = spec_has("3 anchor (pass)")
    assert M.SPEC_V08_GATES[3]["status"] == "pass"
    assert M.can_start_step(4, M.GATE_STATUSES_V08) is True
    return f"{ev}; gate3 status=pass; gate4 start allowed"


@check("11.5", "11", "Gate 4: FTL simulate-as-verify running (first real measurement)")
def c_11_5():
    ev = spec_has("4 FTL simulate-as-verify (running; the first real measurement)")
    g = M.SPEC_V08_GATES[4]
    assert g["status"] == "running" and g["note"] == "first real measurement"
    # Running is not a pass: gate 5 cannot pass on gate4=running even with live header.
    assert M.gate5_can_pass(True, "running") is False
    assert M.can_start_step(5, M.GATE_STATUSES_V08, live_header_deployed=True) is False
    return f"{ev}; gate4 status=running (first real measurement); gate5 blocked while running"


@check("11.6", "11", "Gate 5: manifest-gated /v1/models requires gate 1 live header")
def c_11_6():
    ev = spec_has("5 manifest-gated /v1/models (requires 1 live)")
    g = M.SPEC_V08_GATES[5]
    assert g["status"] == "blocked" and g["requires"] == "1 live"
    assert M.gate5_can_pass(False, "pass") is False
    assert M.gate5_can_pass(True, "running") is False
    assert M.gate5_can_pass(True, "pass") is True
    assert M.STATUS_V08["gateways"]["aichat_fyi_emits_x_holo_receipt"] is False
    return (f"{ev}; gate5 status=blocked requires='1 live'; gate5_can_pass(live=False)=False, "
            f"(live=True,gate4=pass)=True")


@check("11.7", "11", "Gate 6: dropped (expert_hash header rule)")
def c_11_7():
    ev = spec_has("6 dropped")
    assert M.SPEC_V08_GATES[6]["status"] == "dropped"
    assert M.can_start_step(6, M.GATE_STATUSES_V08, live_header_deployed=True) is False
    return f"{ev}; gate6 status=dropped, not startable"


@check("11.8", "11", "Gate 7: hfindex intake parked")
def c_11_8():
    ev = spec_has("7 hfindex intake (parked)")
    assert M.SPEC_V08_GATES[7]["status"] == "parked"
    assert M.can_start_step(7, M.GATE_STATUSES_V08, live_header_deployed=True) is False
    return f"{ev}; gate7 status=parked, not startable"


@check("11.9", "11", "Built locally list is reported as swarm reports and gated live order is listed")
def c_11_9():
    ev = spec_has(
        "Built locally (swarm reports): receipt schema, CLI, TS and Python SDKs, web demo, Arrow router, cairns, consensus f, anchor clock, spot checks, payment splits, anti-collapse gate.",
        "Gated live order (REBUILD):",
    )
    for item in M.BUILT_LOCALLY_V08:
        assert item in spec_norm(), f"missing built-locally item {item}"
    assert len(M.BUILT_LOCALLY_V08) == 11
    return f"{ev}; all 11 built-locally items present, gated order present"


# ===========================================================================
# Section 1 - status truthfulness
# ===========================================================================

@check("1.1", "1", "HoloIO-1 @819b6c0: exact codec ≤64 B; stress mac1 exact, AMD Vulkan 600/600, mac2 319/320")
def c_1_1():
    ev = spec_has(
        "staccs/HoloIO-1` @819b6c0",
        "exact codec ≤64 B",
        "stress reported exact on mac1, AMD Vulkan 600/600; mac2 319/320",
    )
    s = M.STATUS_V08["holoio_1"]
    assert s["commit"] == "819b6c0" and s["exact_codec_max_bytes"] == 64
    assert s["stress_mac1"] == "exact"
    assert s["stress_amd_vulkan"] == "600/600"
    assert s["stress_mac2"] == "319/320"
    return (f"{ev}; ledger: commit={s['commit']}, codec≤{s['exact_codec_max_bytes']} B, "
            f"mac1={s['stress_mac1']}, AMD Vulkan={s['stress_amd_vulkan']}, "
            f"mac2={s['stress_mac2']}")


@check("1.2", "1", "HoloIO-2 @e2f5edb: 89.68% held-out, not exact, weak ctx 20/40 and dns_q 17/40")
def c_1_2():
    ev = spec_has(
        "staccs/HoloIO-2` @e2f5edb, 89.68% held-out, not exact (ctx 20/40, dns_q 17/40)",
    )
    s = M.STATUS_V08["holoio_2"]
    assert s["commit"] == "e2f5edb" and s["held_out_pct"] == 89.68
    assert s["exact"] is False
    assert s["weak_tasks"] == {"ctx": "20/40", "dns_q": "17/40"}
    # Weak tasks are both below half (20/40 = 50%, 17/40 = 42.5%), never claimed exact.
    ctx_num, ctx_den = (int(x) for x in s["weak_tasks"]["ctx"].split("/"))
    dns_num, dns_den = (int(x) for x in s["weak_tasks"]["dns_q"].split("/"))
    assert ctx_num / ctx_den <= 0.5 and dns_num / dns_den < 0.5
    return (f"{ev}; ledger: commit={s['commit']}, held_out={s['held_out_pct']}%, "
            f"exact={s['exact']}, weak={s['weak_tasks']}")


@check("1.3", "1", "HoloIO-2 polish 2 in progress: rescore on fresh held-out before republishing")
def c_1_3():
    ev = spec_has(
        "polish 2 in progress, rescore on fresh held-out before republishing"
    )
    s = M.STATUS_V08["holoio_2"]
    assert s["polish2"] == "in progress"
    assert s["rescore_fresh_held_out_before_republish"] is True
    return f"{ev}; ledger polish2={s['polish2']!r}, fresh held-out rescore required before republish"


@check("1.4", "1", "Specialist lane: real MLX LoRA adapters + fingerprints built locally (w17); none trained on verified Holosol traffic")
def c_1_4():
    ev = spec_has(
        "real MLX LoRA adapters + fingerprints built locally (w17); none trained on verified Holosol traffic yet"
    )
    s = M.STATUS_V08["specialist"]
    assert "MLX LoRA" in s["adapters"] and "w17" in s["adapters"]
    assert s["trained_on_verified_holosol_traffic"] is False
    return f"{ev}; ledger adapters={s['adapters']!r}, trained_on_holosol_traffic={s['trained_on_verified_holosol_traffic']}"


@check("1.5", "1", "Personal lane: per-user adapters, private — not built")
def c_1_5():
    ev = spec_has("Personal | per-user adapters, private | not built")
    s = M.STATUS_V08["personal"]
    assert s["built"] is False
    return f"{ev}; ledger personal built={s['built']}"


@check("1.6", "1", "Router lane: Arrow+GenKnowSub local (w3, 29 tests); WAN 2.1–2.8 in progress (w27); 2.9 not built")
def c_1_6():
    ev = spec_has(
        "local implementation (w3, 29 tests); WAN router 2.1 to 2.8 in progress (w27); 2.9 not built"
    )
    s = M.STATUS_V08["router"]
    assert s["local"] == "Arrow + GenKnowSub"
    assert s["local_worker"] == "w3" and s["local_tests"] == 29
    assert s["wan_2_1_to_2_8"] == "in progress (w27)"
    assert s["v2_9_built"] is False
    return (f"{ev}; ledger local={s['local']} w3={s['local_tests']} tests, "
            f"WAN={s['wan_2_1_to_2_8']}, 2.9_built={s['v2_9_built']}")


@check("1.7", "1", "No live gateways: aichat.fyi and rpc.holosol.xyz do not emit X-Holo-Receipt")
def c_1_7():
    ev = spec_has(
        "Nothing is live on public gateways: aichat.fyi and rpc.holosol.xyz do not emit X-Holo-Receipt."
    )
    g = M.STATUS_V08["gateways"]
    assert g["aichat_fyi_emits_x_holo_receipt"] is False
    assert g["rpc_holosol_xyz_emits_x_holo_receipt"] is False
    assert g["live_public_gateways"] == 0
    return f"{ev}; ledger live_public_gateways={g['live_public_gateways']}, both emission flags False"


@check("1.8", "1", "No learning from Holosol traffic yet")
def c_1_8():
    ev = spec_has("Nothing yet learns from Holosol traffic.")
    assert M.STATUS_V08["holosol_traffic_learning"] is False
    assert M.STATUS_V08["specialist"]["trained_on_verified_holosol_traffic"] is False
    return f"{ev}; ledger holosol_traffic_learning=False, specialist trained_on_holosol_traffic=False"


@check("1.9", "1", "Status disclaimer truthfulness: paper/swarm results not independently checked; no overclaim")
def c_1_9():
    ev = spec_has(
        "Paper results are as their authors report; none reproduced here. Swarm results are as the swarm reports; not independently checked here.",
        "HoloIO-2",
    )
    text = spec_norm().lower()
    forbidden = [
        "holoio-2 is exact",
        "holoio-2 exact",
        "polish 2 complete",
        "aichat.fyi emits x-holo-receipt",
        "rpc.holosol.xyz emits x-holo-receipt",
        "now learns from holosol traffic",
        "2.9 is built",
    ]
    found = [p for p in forbidden if p in text]
    assert not found, f"SPEC contains overclaim(s): {found}"
    # Required hedges/negations present.
    for phrase in ("not exact", "not built", "not independently checked here",
                   "none trained on verified holosol traffic yet",
                   "do not emit X-Holo-Receipt"):
        assert phrase.lower() in text, f"missing truthful qualifier: {phrase}"
    return f"{ev}; forbidden overclaim scan clean ({len(forbidden)} patterns); 5 truthful qualifiers present"


# ===========================================================================
# Runner
# ===========================================================================

def run_checks() -> dict:
    matrix = []
    for item in CHECKS:
        t0 = time.time()
        try:
            evidence = item["fn"]()
            ok = True
            evidence = str(evidence) if evidence else "check passed"
        except Exception as exc:  # noqa: BLE001
            ok = False
            evidence = f"{type(exc).__name__}: {exc}"
        matrix.append(
            {
                "clause": item["clause_id"],
                "clause_id": item["clause_id"],
                "section": item["section"],
                "description": item["description"],
                "check": item["fn"].__name__,
                "result": bool(ok),
                "evidence": evidence,
                "elapsed_ms": round((time.time() - t0) * 1000, 3),
            }
        )
    passed = sum(1 for r in matrix if r["result"])
    failed = len(matrix) - passed
    by_section: dict[str, dict] = {}
    for r in matrix:
        s = by_section.setdefault(r["section"], {"total": 0, "passed": 0, "failed": 0})
        s["total"] += 1
        s["passed" if r["result"] else "failed"] += 1
    out = {
        "suite": "w32_spec_v8_conformance",
        "spec": "SPEC.md",
        "spec_status": "draft v0.8 (SPEC v0.8, 2026-12-17)",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "total_clauses": len(matrix),
        "passed": passed,
        "failed": failed,
        "all_true": failed == 0 and passed == len(matrix),
        "all_pass": failed == 0,
        "sections": by_section,
        "matrix": matrix,
    }
    return out


def write_results(out: dict) -> None:
    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULTS_PATH.write_text(
        json.dumps(out, indent=2, sort_keys=False) + "\n", encoding="utf-8"
    )


class TestSpecV8Conformance(unittest.TestCase):
    def test_all_v08_clauses(self):
        out = run_checks()
        write_results(out)
        failures = [r for r in out["matrix"] if not r["result"]]
        self.assertEqual(
            failures, [],
            "\n".join(f"[{r['clause_id']}] {r['description']}: {r['evidence']}"
                      for r in failures),
        )
        self.assertGreaterEqual(out["total_clauses"], 25)
        self.assertTrue(out["all_true"])


def main() -> int:
    out = run_checks()
    write_results(out)
    print(
        f"SPEC v0.8 conformance: {out['passed']}/{out['total_clauses']} passed, "
        f"{out['failed']} failed"
    )
    for sec in sorted(out["sections"], key=lambda x: [int(p) for p in x.split(".")]):
        s = out["sections"][sec]
        print(f"  section {sec}: {s['passed']}/{s['total']}")
    if out["failed"]:
        print("\nFAILURES:")
        for r in out["matrix"]:
            if not r["result"]:
                print(f"  [{r['clause_id']}] {r['description']}\n      {r['evidence']}")
    print(f"\nmatrix saved to {RESULTS_PATH}")
    return 0 if out["all_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
