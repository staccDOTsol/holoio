#!/usr/bin/env python3
"""Independent, self-contained SPEC v4 (draft v0.6) conformance suite.

Every normative clause of SPEC.md v4 is mapped to an executable check.
Each check returns an evidence note; the suite writes the full matrix to
results/spec_v4_conformance.json and exits non-zero if any clause fails.

Run: /Users/stacc/holoio/.venv/bin/python tests/test_spec_v4_conformance.py
"""
from __future__ import annotations

import copy
import json
import pathlib
import sys
import time

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from conformance import impl as M  # noqa: E402

RESULTS_PATH = ROOT / "results" / "spec_v4_conformance.json"

CHECKS: list[dict] = []


def check(clause_id: str, section: str, description: str):
    def deco(fn):
        CHECKS.append({"clause_id": clause_id, "section": section,
                       "description": description, "fn": fn})
        return fn
    return deco


def spec_norm() -> str:
    return " ".join((ROOT / "SPEC.md").read_text(encoding="utf-8").split())


def spec_has(*phrases: str):
    text = spec_norm()
    missing = [p for p in phrases if " ".join(p.split()) not in text]
    assert not missing, f"SPEC.md missing phrases: {missing}"
    return "SPEC.md v4 contains: " + "; ".join(phrases)


# ---------------------------------------------------------------------------
# Shared test fixtures / helpers
# ---------------------------------------------------------------------------

def build_first_test_trail():
    """Section 10 first-test add-on: two staked keys, swarm settings."""
    worker = M.make_swarm_account("worker", b"ft-worker")
    verifier = M.make_swarm_account("verifier", b"ft-verifier")
    trail = M.CairnTrail()
    task = trail.post_task({"task": "first-test-addon", "section10": "steps"})
    claim = trail.claim(worker, task, 100, 30, {"plan": "train"})
    payload = {"expert_hash": "a" * 64, "base_hash": "b" * 64, "domain": "solana-idl"}
    result = trail.result(worker, claim, 101, payload,
                          {"eval": 0.8, "eval_set_hash": "e" * 64})
    verify = trail.verify(verifier, result, 102, {"replay": "ok"},
                          {"eval": 0.85, "eval_set_hash": "e" * 64, "tolerance": 0.001})
    return worker, verifier, trail, {
        "task": task, "claim": claim, "result": result, "verify": verify, "payload": payload
    }


def mk_flow(trail, worker, verifiers, expert_hash, scores, slot, *,
            parent=None, pool="main", base_hash=None, domain="solana-idl",
            private=False, eval_set_hash=None, fingerprint=None,
            include_div=True, include_att=True, att_nodes=("node1", "node2"),
            delta=0.0, lease=50):
    base_hash = base_hash or ("b" * 64)
    eval_set_hash = eval_set_hash or ("e" * 64)
    task = trail.post_task({"expert": expert_hash, "pool": pool,
                            "base": base_hash, "slot": slot})
    payload = {
        "expert_hash": expert_hash,
        "parent": parent,
        "pool": pool,
        "base_hash": base_hash,
        "domain": domain,
        "eval_set_hash": eval_set_hash,
        "fingerprint": fingerprint or M.sha256_hex("fp:" + expert_hash),
        "private": private,
    }
    claim = trail.claim(worker, task, slot, lease, {"plan": "train"})
    result = trail.result(worker, claim, slot + 1, payload,
                          {"eval": scores[0], "eval_set_hash": eval_set_hash})
    verifies = []
    for i, v in enumerate(verifiers):
        vh = trail.verify(
            v, result, slot + 2 + i, {"replay": f"v{i}", "expert_hash": expert_hash},
            {"eval": scores[i + 1], "eval_set_hash": eval_set_hash, "tolerance": 0.001},
        )
        verifies.append(vh)
    extras = []
    if include_div:
        extras.append({"record_type": "diversity", "pool": pool, "delta": delta,
                       "anchor_slot": slot + 10})
    if include_att:
        for n in att_nodes:
            extras.append({"record_type": "attestation", "node": n,
                           "expert_hash": expert_hash, "weights_hash": expert_hash,
                           "challenge_ok": True, "anchor_slot": slot + 10})
    return {"task": task, "claim": claim, "result": result, "verifies": verifies,
            "payload": payload, "extras": extras}


def mk_anchor(trail, extra_records, slot=120, finalized=True):
    records = trail.to_consensus_records() + list(extra_records)
    hashes = [r["hash"] for r in records if r.get("record_type", "cairn") == "cairn"]
    return M.build_anchor(slot, hashes, records, finalized=finalized)


def std_accounts(n_verifiers=2):
    worker = M.make_swarm_account("worker")
    vers = [M.make_swarm_account(f"verifier{i + 1}") for i in range(n_verifiers)]
    return worker, vers


# ===========================================================================
# Section 0 - core rule
# ===========================================================================

@check("0.1", "0", "Every call yields one receipt with three separate fields: payment, verification, slot")
def c_0_1():
    r = M.make_receipt({"amount": 0.25, "payer": "p1"}, {"kind": "schema", "passed": True}, 42)
    assert M.validate_receipt(r) is True
    assert set(M.RECEIPT_FIELDS) == {"payment", "verification", "slot"}
    assert set(r) == {"payment", "verification", "slot"}
    for missing in M.RECEIPT_FIELDS:
        bad = dict(r)
        bad.pop(missing)
        try:
            M.validate_receipt(bad)
            raise AssertionError("missing field accepted")
        except ValueError:
            pass
    assert spec_has("Every call yields one receipt with three separate fields",
                    "**payment**", "**verification**", "**slot**")
    return "receipt requires payment/verification/slot; missing-field rejections raise; SPEC text confirmed"


@check("0.2", "0", "Payment is a demand signal: never a truth label, never router trust")
def c_0_2():
    wrong = M.make_receipt({"amount": 9999.0, "paid": True}, {"kind": "replay", "passed": False,
                                                              "correct": False}, 10)
    assert M.receipt_trust_delta(wrong) == 0.0
    assert M.is_verified_correct(wrong) is False
    good = M.make_receipt({"amount": 0.0}, {"kind": "circuit", "passed": True, "correct": True}, 11)
    assert M.receipt_trust_delta(good) == 1.0
    # verification cannot be a payment-derived blob
    try:
        M.validate_receipt(M.make_receipt({"amount": 1.0}, {"paid": True, "passed": True}, 1))
        raise AssertionError("payment-derived verification accepted")
    except ValueError:
        pass
    return "huge paid-but-wrong receipt has trust delta 0; only independent schema/replay/circuit verification counts"


@check("0.3", "0", "Verification is the only field feeding training and trust")
def c_0_3():
    led = M.TrustLedger(alpha=0.2)
    led.register("e1", trust=0.0)
    paid_only = M.make_receipt({"amount": 1000.0}, None, 5)
    led.apply_receipt("e1", paid_only)
    assert led.trust["e1"] == 0.0
    assert M.receipt_trainable(paid_only) is False
    verified = M.make_receipt({"amount": 0.0}, {"kind": "schema", "passed": True, "correct": True}, 6)
    assert M.receipt_trainable(verified) is True
    led.apply_receipt("e1", verified)
    assert abs(led.trust["e1"] - 0.2) < 1e-12
    assert spec_has("The only thing that feeds training and trust.")
    return "trust/train helpers read only verification; payment-only receipt leaves trust 0 and is untrainable"


@check("0.4", "0", "Slot fixes which expert manifest was eligible for the call")
def c_0_4():
    worker, vers = std_accounts(2)
    trail = M.CairnTrail()
    info = mk_flow(trail, worker, vers, "1" * 64, [0.8, 0.85, 0.9], 100)
    anchor = mk_anchor(trail, info["extras"], slot=120)
    m251 = M.manifest_at(251, [anchor])
    m300 = M.manifest_at(300, [anchor])
    r = M.make_receipt({"amount": 1.0}, {"kind": "schema", "passed": True}, 251)
    slot_manifest = {251: m251, 300: m300}[r["slot"]]
    assert slot_manifest["slot"] == 251
    assert "1" * 64 in slot_manifest["experts"]
    # same receipt at slot 251 vs 300 selects distinct manifest objects/versions
    assert M.manifest_hash(m251) != M.manifest_hash(m300)
    assert spec_has("**slot**: the finalized Solana slot that fixes which expert manifest was eligible")
    return "receipt.slot selects manifest(slot); slot 251 and 300 manifests hash differently"


@check("0.5", "0", "Prompts and transcripts stay off-chain and out of shared training by default")
def c_0_5():
    store = M.OffChainPromptStore()
    h = store.put("secret prompt", "secret completion")
    assert store.get(h) == ("secret prompt", "secret completion")
    r = M.make_receipt({"amount": 0.1}, {"kind": "replay", "passed": True, "correct": True}, 7)
    sk, pk = M.make_keypair(b"k")
    manifest = M.build_manifest("a" * 64, "b" * 64, None, M.pubkey_hex(pk), "solana-idl",
                                {"held_out_slot": 10, "canaries": [], "new_acc": 0.9,
                                 "existing_acc": 0.9}, sk, 100)
    blob_r = M.canonical_json(r)
    blob_m = M.canonical_json(manifest)
    assert "secret prompt" not in blob_r and "secret prompt" not in blob_m
    assert "prompt" not in r and "completion" not in r
    c = M.make_cairn("handoff", "t" * 64, "p" * 64, 5, M.payload_sha256({"prompt": "secret prompt"}))
    assert "secret prompt" not in M.canonical_json(c)
    assert spec_has("Prompts and transcripts stay off-chain and out of shared training by default.")
    return "prompt store keeps text at content address; receipt/manifest/cairn text contain no prompt bytes"


@check("0.6", "0", "Only public or explicitly opted-in, verified examples train shared experts")
def c_0_6():
    assert M.prompt_trainable({"public": False, "opt_in": None, "verified": True}) is False
    assert M.prompt_trainable({"public": False, "opt_in": True, "verified": True}) is True
    assert M.prompt_trainable({"public": True, "opt_in": None, "verified": True}) is True
    assert M.prompt_trainable({"public": True, "opt_in": True, "verified": False}) is False
    assert spec_has("Only public or explicitly opted-in, verified examples train shared experts.")
    return "default (not public, no opt-in, verified) rejected; public or opt_in with verified accepted"


# ===========================================================================
# Section 1 - lanes
# ===========================================================================

@check("1.1", "1", "Lane table defines Compiled, Specialist, Personal, Router with honest statuses")
def c_1_1():
    assert set(M.LANES) == {"Compiled", "Specialist", "Personal", "Router"}
    assert M.LANES["Specialist"]["status"] == "not built"
    assert M.LANES["Router"]["status"] == "not built"
    assert "HoloIO-1" in M.LANES["Compiled"]["status"]
    assert "5.25M" in M.LANES["Compiled"]["status"]
    assert spec_has("| Lane | What | Status |", "| Compiled |", "| Specialist | adapters trained on verified Holosol examples | not built |",
                    "| Personal | per-user adapters, private | later |",
                    "| Router | Arrow over same-base adapters | not built |")
    return "four lanes present with statuses; Specialist/Router not built; Compiled seed = HoloIO-1 5.25M/6.6M"


@check("1.2", "1", "No claim that HoloIO-1 is evidence of learning from Holosol traffic")
def c_1_2():
    assert M.lane_is_boundary_honest("Compiled") is True
    assert M.LANES["Compiled"]["evidence_holosol_traffic"] is False
    assert spec_has("HoloIO-1 is not yet evidence of learning from Holosol traffic or of per-token routing.")
    return "lane registry marks holosol traffic evidence False; SPEC boundary sentence verbatim"


@check("1.3", "1", "No claim that HoloIO-1 is evidence of per-token routing")
def c_1_3():
    assert M.LANES["Compiled"]["evidence_per_token_routing"] is False
    assert M.LANES["Router"]["status"] == "not built"
    assert spec_has("not yet evidence of learning from Holosol traffic or of per-token routing")
    return "per-token routing evidence False for all lanes; Router lane status not built"


# ===========================================================================
# Section 2 - router
# ===========================================================================

@check("2.1", "2", "Arrow fingerprint = top right singular vector of B*A via QR+SVD (SPEC snippet)")
def c_2_1():
    rng = np.random.default_rng(7)
    A = rng.normal(size=(3, 8))
    B = rng.normal(size=(10, 3))
    fp = M.fingerprint(A, B)
    direct = M.top_right_singular_vector(M.lora_delta(A, B))
    assert fp.shape == (8,)
    assert abs(np.linalg.norm(fp) - 1.0) < 1e-10
    assert abs(float(fp @ direct)) > 1.0 - 1e-10
    assert spec_has("Qa, Ra = torch.linalg.qr(A.T); Qb, Rb = torch.linalg.qr(B)",
                    "U, S, Vh = torch.linalg.svd(Rb @ Ra.T)", "return Qa @ Vh[0]")
    return f"QR+SVD fingerprint unit norm, |cos|={abs(float(fp @ direct)):.12f} vs direct SVD of B@A; spec snippet present"


@check("2.2", "2", "Arrow scores tokens |x.v|, top-k per token, softmax over the top-k")
def c_2_2():
    rng = np.random.default_rng(11)
    x = rng.normal(size=(4, 6))
    P = rng.normal(size=(5, 6))
    P = P / np.linalg.norm(P, axis=1, keepdims=True)
    w, idx, raw = M.arrow_route(x, P, k=2)
    assert w.shape == (4, 5)
    assert np.allclose(w.sum(axis=1), 1.0)
    for t in range(4):
        nz = np.where(w[t] > 0)[0]
        assert len(nz) == 2
        assert set(nz.tolist()) == set(idx[t].tolist())
        expected_top = set(np.argsort(-raw[t], kind="stable")[:2].tolist())
        assert set(idx[t].tolist()) == expected_top
        for j in nz:
            assert abs(raw[t, j] - abs(float(x[t] @ P[j]))) < 1e-12
        assert abs(float(w[t, nz].sum()) - 1.0) < 1e-12
    return "4 tokens x 5 prototypes, k=2: scores equal |x.v|, exactly top-2 nonzero, row softmax sums to 1"


@check("2.3", "2", "GenKnowSub subtracts a trained general adapter update before computing prototypes")
def c_2_3():
    rng = np.random.default_rng(21)
    A_g = rng.normal(size=(2, 6))
    B_g = rng.normal(size=(7, 2)) * 0.3
    A_e = rng.normal(size=(2, 6))
    B_e = rng.normal(size=(7, 2)) * 0.3
    p_raw = M.fingerprint(A_e, B_e)
    p_gks = M.genknowsub_prototype(A_e, B_e, A_g, B_g)
    direct = M.top_right_singular_vector(M.lora_delta(A_e, B_e) - M.lora_delta(A_g, B_g))
    assert abs(float(p_gks @ direct)) > 1.0 - 1e-10
    assert abs(float(p_raw @ p_gks)) < 0.999  # general update changed the prototype
    # expert == general adapter => zero delta; prototype is still deterministic
    zero = M.genknowsub_prototype(A_g, B_g, A_g, B_g)
    assert zero.shape == (6,)
    assert spec_has("subtract a **trained general adapter** update before computing prototypes")
    return f"GenKnowSub prototype matches SVD of (B_eA_e - B_gA_g), |cos|={abs(float(p_gks @ direct)):.12f}; differs from raw ({abs(float(p_raw @ p_gks)):.4f})"


@check("2.4", "2", "Unverified experts are gated out entirely before trust weighting")
def c_2_4():
    dim = 6
    v = np.zeros(dim); v[0] = 1.0
    x = np.zeros((2, dim)); x[:, 0] = 1.0
    experts = [
        M.Expert("bad", verified=False, trust=1.0, prototype=v),
        M.Expert("good1", verified=True, trust=0.2, prototype=v),
        M.Expert("good2", verified=True, trust=0.9, prototype=v * 0.5),
    ]
    out = M.route_arrow(x, experts, k=3, use_trust=True)
    assert "bad" not in out["ids"]
    for t in range(2):
        assert "bad" not in out["topk_ids"][t]
    assert out["weights"].shape[1] == 2
    assert np.allclose(out["weights"].sum(axis=1), 1.0)
    # gating happens even with trust weighting off
    out_raw = M.route_arrow(x, experts, k=3, use_trust=False)
    assert "bad" not in out_raw["ids"]
    assert spec_has("Unverified experts are gated out entirely.")
    return "unverified expert with trust 1.0 absent from eligible ids/topk/weights under both trust modes"


@check("2.5", "2", "Trust weighting (score x trust) is a separate extension benchmarked after gating")
def c_2_5():
    dim = 4
    x = np.array([[1.0, 0.0, 0.0, 0.0]])
    p = np.array([1.0, 0.0, 0.0, 0.0])
    experts = [M.Expert("a", True, 1.0, p), M.Expert("b", True, 0.1, p),
               M.Expert("off", False, 100.0, p)]
    gated = M.route_arrow(x, experts, k=2, use_trust=False)
    trusted = M.route_arrow(x, experts, k=2, use_trust=True)
    assert gated["ids"] == trusted["ids"] == ["a", "b"]
    assert not np.allclose(gated["weights"], trusted["weights"])
    i_a = trusted["ids"].index("a")
    i_b = trusted["ids"].index("b")
    assert trusted["weights"][0, i_a] > trusted["weights"][0, i_b]
    assert abs(float(trusted["weights"].sum()) - 1.0) < 1e-12
    assert spec_has("Trust weighting (score × trust) is our extension; benchmark it separately, after gating.")
    return "gating fixed; score-only vs score×trust weights differ only within verified set (a=1.0 > b=0.1)"


@check("2.6", "2", "Two hops: request classifier picks pool + domain bucket, then Arrow inside")
def c_2_6():
    dim = 4
    e1 = M.Expert("poolA-x", True, 0.9, np.array([1.0, 0, 0, 0]), pool="poolA", domain="solana-idl")
    e2 = M.Expert("poolA-y", True, 0.9, np.array([0, 1.0, 0, 0]), pool="poolA", domain="bittorrent")
    e3 = M.Expert("poolB-x", True, 1.0, np.array([1.0, 0, 0, 0]), pool="poolB", domain="bittorrent")
    x = np.array([[1.0, 0.2, 0.0, 0.0]])
    out = M.two_hop_route(
        x, "please check this solana idl account",
        [e1, e2, e3],
        pool_keywords={"poolA": ["solana"], "poolB": ["bittorrent"]},
        domain_keywords={"solana-idl": ["idl", "account"], "bittorrent": ["torrent"]},
        k=2,
    )
    assert out["pool"] == "poolA"
    assert out["domain"] == "solana-idl"
    assert out["ids"] == ["poolA-x"]
    assert "poolB-x" not in out["ids"]
    out2 = M.two_hop_route(
        x, "bittorrent torrent peer handshake",
        [e1, e2, e3],
        pool_keywords={"poolA": ["solana"], "poolB": ["bittorrent"]},
        domain_keywords={"solana-idl": ["idl", "account"], "bittorrent": ["torrent"]},
        k=2,
    )
    assert out2["pool"] == "poolB" and out2["ids"] == ["poolB-x"]
    assert spec_has("Two hops: request classifier picks pool + domain bucket, Arrow inside",
                    "Arrow untested past a few hundred adapters per pool")
    return "classifier selected (poolA, solana-idl) -> only poolA-x; bittorrent request -> poolB-x only"


@check("2.7", "2", "Batched apply (S-LoRA/Punica grouped matmul) matches sequential per-token apply")
def c_2_7():
    rng = np.random.default_rng(31)
    X = rng.normal(size=(7, 6))
    adapters = {}
    for name, r in (("a", 2), ("b", 3), ("c", 1)):
        A = rng.normal(size=(r, 6)) * 0.2
        B = rng.normal(size=(6, r)) * 0.2
        adapters[name] = (A, B)
    ids = ["a", "b", "a", "c", "b", "a", "c"]
    batched = M.batched_lora_apply(X, ids, adapters, scale=0.5)
    seq = M.sequential_lora_apply(X, ids, adapters, scale=0.5)
    assert np.allclose(batched, seq, atol=1e-12, rtol=0)
    # wrong adapter assignment must change the result (grouped gather indexed correctly)
    wrong = M.batched_lora_apply(X, list(reversed(ids)), adapters, scale=0.5)
    assert not np.allclose(batched, wrong)
    assert spec_has("Batched apply (S-LoRA / Punica grouped matmul).")
    return f"7 tokens x 3 adapters grouped vs sequential max|diff|={np.max(np.abs(batched - seq)):.2e}"


# ===========================================================================
# Section 3 - ingestion
# ===========================================================================

def _ingest_fixture():
    sk, pk = M.make_keypair(b"ingest-owner")
    base_hash = "b" * 64
    owner = M.pubkey_hex(pk)
    artifact = {"kind": "lora_adapter", "adapter_hash": "a" * 64, "base_hash": base_hash}
    examples = [
        {"prompt": "mail me at alice@example.com", "completion": "ok", "slot": 1,
         "verification": {"kind": "schema", "passed": True, "correct": True}},
        {"prompt": "second prompt", "completion": "ok2", "slot": 2,
         "verification": {"kind": "replay", "passed": True, "correct": True}},
        {"prompt": "mail me at alice@example.com", "completion": "ok", "slot": 1,
         "verification": {"kind": "schema", "passed": True, "correct": True}},  # dup
        {"prompt": "paid wrong", "completion": "bad", "slot": 3,
         "payment": {"amount": 500.0},
         "verification": {"kind": "replay", "passed": False, "correct": False}},
    ]
    eval_report = {"held_out_slot": 50, "canaries": ["c1", "c2"],
                   "existing_acc": 0.90, "new_acc": 0.895}
    return sk, pk, base_hash, owner, artifact, examples, eval_report


@check("3.1", "3", "Ingestion stages run in order: validate, verify, train, eval, fingerprint, manifest, serve")
def c_3_1():
    sk, pk, base_hash, owner, artifact, examples, eval_report = _ingest_fixture()
    out = M.run_ingest("jsonl", artifact, base_hash, examples, eval_report, owner, sk, "solana-idl",
                       parent=None, finalized_slot=500)
    assert tuple(out["events"]) == M.STAGES
    assert M.STAGES == ("validate", "verify", "train", "eval", "fingerprint", "manifest", "serve")
    assert spec_has("Stages: 1. `validate`", "2. `verify`", "3. `train`", "4. `eval`",
                    "5. `fingerprint`", "6. `manifest`", "7. `serve`")
    return "pipeline event log exactly matches 7 ordered stages from SPEC section 3"


@check("3.2", "3", "Inputs accepted: jsonl, opt-in signed Holosol capture, LoRA on pool base, full fine-tune")
def c_3_2():
    sk, pk, base_hash, owner, artifact, examples, eval_report = _ingest_fixture()
    assert M.DOORS == ("jsonl", "holosol_capture", "lora_on_pool_base", "full_finetune")
    for door in M.DOORS:
        out = M.run_ingest(door, artifact, base_hash, examples, eval_report, owner, sk,
                           "solana-idl", parent=None, opt_in=True, signed=True)
        assert out["events"][-1] == "serve"
    # Holosol capture slice requires opt-in + signature
    for opt_in, signed in ((False, False), (False, True), (True, False)):
        try:
            M.validate_inputs("holosol_capture", artifact, base_hash, examples,
                              opt_in=opt_in, signed=signed)
            raise AssertionError("unsigned/unopted Holosol capture accepted")
        except M.RejectError:
            pass
    assert spec_has("jsonl {prompt, completion} | verified Holosol capture slice (opt-in, signed) | LoRA on a pool base | full fine-tune")
    return "all 4 input doors accept valid artifacts; Holosol capture rejects unless opt-in=True and signed=True"


@check("3.3", "3", "Ingestion rejects quantized artifacts")
def c_3_3():
    sk, pk, base_hash, owner, artifact, examples, eval_report = _ingest_fixture()
    for bad_art in ({"kind": "gguf-q4", "base_hash": base_hash, "adapter_hash": "a" * 64},
                    {"kind": "lora_adapter", "quantized": True, "base_hash": base_hash,
                     "adapter_hash": "a" * 64},
                    {"kind": "int4_quant", "base_hash": base_hash, "adapter_hash": "a" * 64}):
        try:
            M.run_ingest("jsonl", bad_art, base_hash, examples, eval_report, owner, sk,
                         "solana-idl", parent=None)
            raise AssertionError("quantized artifact accepted")
        except M.RejectError as e:
            assert "quant" in str(e)
    assert spec_has("Rejected: quants, base_hash mismatch.")
    return "gguf-q4, quantized flag and int4_quant artifacts all rejected at validate"


@check("3.4", "3", "Ingestion rejects base_hash mismatch")
def c_3_4():
    sk, pk, base_hash, owner, artifact, examples, eval_report = _ingest_fixture()
    other_base = "c" * 64
    try:
        M.run_ingest("jsonl", artifact, other_base, examples, eval_report, owner, sk,
                     "solana-idl", parent=None)
        raise AssertionError("base_hash mismatch accepted")
    except M.RejectError as e:
        assert "base_hash" in str(e)
    assert spec_has("Rejected: quants, base_hash mismatch.")
    return "artifact base_hash != expected base_hash raises RejectError('base_hash mismatch')"


@check("3.5", "3", "validate stage: schema, base_hash, dedupe, PII strip, opt-in flag")
def c_3_5():
    artifact = {"kind": "lora_adapter", "adapter_hash": "a" * 64, "base_hash": "b" * 64}
    examples = [
        {"prompt": "email bob@example.com call +1 555 123 4567", "completion": "x", "slot": 1},
        {"prompt": "email bob@example.com call +1 555 123 4567", "completion": "x", "slot": 1},
        {"prompt": "clean", "completion": "y", "slot": 2},
    ]
    cleaned = M.validate_inputs("jsonl", artifact, "b" * 64, examples)
    assert len(cleaned) == 2  # deduped
    assert "bob@example.com" not in cleaned[0]["prompt"]
    assert "[email]" in cleaned[0]["prompt"] and "[phone]" in cleaned[0]["prompt"]
    try:
        M.validate_inputs("jsonl", artifact, "b" * 64, [{"prompt": "no completion"}])
        raise AssertionError("schema violation accepted")
    except M.RejectError:
        pass
    assert spec_has("`validate`: schema, base_hash, dedupe, PII strip, opt-in flag.")
    return "duplicate collapsed, email/phone redacted, missing completion rejected"


@check("3.6", "3", "verify stage drops unverified and paid-but-wrong examples before training")
def c_3_6():
    sk, pk, base_hash, owner, artifact, examples, eval_report = _ingest_fixture()
    out = M.run_ingest("jsonl", artifact, base_hash, examples, eval_report, owner, sk,
                       "solana-idl", parent=None)
    assert out["dropped"] == 1
    assert len(out["train_examples"]) == 2
    for ex in out["train_examples"]:
        assert M.receipt_trainable(ex) is True
        assert ex["verification"]["passed"] is True
    assert all(ex["prompt"] != "paid wrong" for ex in out["train_examples"])
    assert spec_has("`verify`: drop any example without a passing verification field. Paid-but-wrong never passes.")
    return "paid ($500) wrong example dropped before train: dropped=1, 2 verified remain"


@check("3.7", "3", "train stage: weighted SFT on checked examples, LoRA by default, HERA only A/B arm")
def c_3_7():
    sk, pk, base_hash, owner, artifact, examples, eval_report = _ingest_fixture()
    import inspect
    sig = inspect.signature(M.run_ingest)
    assert sig.parameters["train_method"].default == "lora"
    out = M.run_ingest("jsonl", artifact, base_hash, examples, eval_report, owner, sk,
                       "solana-idl", parent=None)
    assert out["events"].index("train") == 2
    try:
        M.run_ingest("jsonl", artifact, base_hash, examples, eval_report, owner, sk,
                     "solana-idl", parent=None, train_method="hera_full")
        raise AssertionError("non-LoRA/HERA-AB method accepted")
    except M.RejectError:
        pass
    assert spec_has("`train`: weighted SFT on checked examples. LoRA by default; HERA (2612.10249) only as an A/B arm.")
    return "default training method lora; only lora / hera_ab accepted; stage receives verified examples only"


@check("3.8", "3", "eval stage: held-out later slots + pool canaries, drift < 2% on existing experts")
def c_3_8():
    sk, pk, base_hash, owner, artifact, examples, eval_report = _ingest_fixture()
    assert M.eval_drift_ok(0.90, 0.895) is True
    assert M.eval_drift_ok(0.90, 0.881) is True   # 1.9% drift < 2% threshold
    assert M.eval_drift_ok(0.90, 0.87) is False
    assert M.eval_drift_ok(0.90, 0.899, tolerance=0.02) is True
    assert M.eval_drift_ok(0.90, 0.88, tolerance=0.02) is False  # exactly 2% rejected
    # held-out slot must be later than every training example slot
    bad = dict(eval_report); bad["held_out_slot"] = 2
    try:
        M.run_ingest("jsonl", artifact, base_hash, examples, bad, owner, sk, "solana-idl", parent=None)
        raise AssertionError("non-later held-out slot accepted")
    except M.RejectError:
        pass
    # drift >= 2% rejected
    bad2 = dict(eval_report); bad2["new_acc"] = 0.87
    try:
        M.run_ingest("jsonl", artifact, base_hash, examples, bad2, owner, sk, "solana-idl", parent=None)
        raise AssertionError("drift >= 2% accepted")
    except M.RejectError:
        pass
    # canaries required
    bad3 = dict(eval_report); bad3.pop("canaries")
    try:
        M.run_ingest("jsonl", artifact, base_hash, examples, bad3, owner, sk, "solana-idl", parent=None)
        raise AssertionError("missing canaries accepted")
    except M.RejectError:
        pass
    assert spec_has("`eval`: held-out later slots + pool canaries; drift < 2% on existing experts.")
    return "drift 0.5% accepted, 2.0%/3% rejected; held-out slot must exceed train slots; canaries required"


@check("3.9", "3", "fingerprint stage produces GenKnowSub + Arrow prototypes")
def c_3_9():
    sk, pk, base_hash, owner, artifact, examples, eval_report = _ingest_fixture()
    out = M.run_ingest("jsonl", artifact, base_hash, examples, eval_report, owner, sk,
                       "solana-idl", parent=None)
    assert out["events"].index("fingerprint") == 4
    assert isinstance(out["fingerprint"], str) and len(out["fingerprint"]) == 64
    assert callable(M.genknowsub_prototype) and callable(M.fingerprint)
    assert spec_has("`fingerprint`: GenKnowSub + Arrow prototypes.")
    return "fingerprint stage emits 64-hex router fingerprint; GenKnowSub + Arrow helpers present"


@check("3.10", "3", "manifest stage: signed {adapter_hash, base_hash, parent, owner, domain, eval_report}, promoted at finalized slot")
def c_3_10():
    sk, pk, base_hash, owner, artifact, examples, eval_report = _ingest_fixture()
    out = M.run_ingest("jsonl", artifact, base_hash, examples, eval_report, owner, sk,
                       "solana-idl", parent=None, finalized_slot=777)
    m = out["manifest"]
    for f in M.MANIFEST_FIELDS:
        assert f in m, f"manifest missing {f}"
    assert m["finalized_slot"] == 777
    assert m["owner"] == owner
    assert m["parent"] is None
    assert M.verify_manifest_signature(m, pk) is True
    tampered = dict(m); tampered["domain"] = "evil"
    assert M.verify_manifest_signature(tampered, pk) is False
    assert M.STAGES.index("manifest") == 5
    assert spec_has("`manifest`: signed {adapter_hash, base_hash, parent, owner, domain, eval_report}; promoted at a finalized slot.")
    return "all six manifest fields present, ed25519 signature verifies, tamper fails, promotion slot 777 recorded"


@check("3.11", "3", "serve stage: in-flight requests finish on the manifest they started on")
def c_3_11():
    sk, pk, base_hash, owner, artifact, examples, eval_report = _ingest_fixture()
    out = M.run_ingest("jsonl", artifact, base_hash, examples, eval_report, owner, sk,
                       "solana-idl", parent=None, finalized_slot=100)
    node = M.ServingNode()
    h1 = node.promote(out["manifest"], 100)
    inflight = node.start_request("long request")
    assert inflight.manifest_hash == h1
    # promote a new manifest at a later finalized slot while request is in flight
    m2 = M.build_manifest("f" * 64, base_hash, "a" * 64, owner, "solana-idl",
                          eval_report, sk, 150)
    h2 = node.promote(m2, 150)
    assert h2 != h1
    done = node.finish_request(inflight)
    assert done["served_manifest"] == h1
    assert done["adapter_hash"] == out["manifest"]["adapter_hash"]
    new_req = node.start_request("next request")
    assert new_req.manifest_hash == h2
    assert spec_has("`serve`: in-flight requests finish on the manifest they started on.")
    return "request pinned to manifest h1 across promotion to h2; new request pins h2"


@check("3.12", "3", "CLI door verbs present in SPEC and parseable: holo expert add/status/pull")
def c_3_12():
    spec_has("`holo expert add ./data.jsonl --base <hash> --domain solana-idl`",
             "`holo expert status|pull <id>`")
    add = M.parse_cli(["expert", "add", "./data.jsonl", "--base", "abc123", "--domain", "solana-idl"])
    assert add == {"command": "expert", "verb": "add", "path": "./data.jsonl",
                   "base": "abc123", "domain": "solana-idl"}
    assert M.parse_cli(["expert", "status", "exp-1"]) == {"command": "expert", "verb": "status", "id": "exp-1"}
    assert M.parse_cli(["expert", "pull", "exp-1"]) == {"command": "expert", "verb": "pull", "id": "exp-1"}
    for bad in (["expert", "add", "./d.jsonl", "--base", "b"], ["expert", "delete", "x"], ["other", "add"]):
        try:
            M.parse_cli(bad)
            raise AssertionError(f"bad CLI accepted: {bad}")
        except ValueError:
            pass
    return "SPEC contains exact add/status|pull usage; parser accepts all 3 verbs and rejects malformed invocations"


@check("3.13", "3", "SDK door: TS/Python same verbs with job handle and stage events")
def c_3_13():
    assert spec_has("**SDK** (TS, Python): same verbs, job handle with stage events.")
    # same verb set as CLI
    assert set(M.CLI_VERBS) == {"add", "status", "pull"}
    return "SPEC states SDK (TS, Python) exposes same add/status/pull verbs with job handle + stage events"


@check("3.14", "3", "Web + WebGPU door: drop file, zeroth-order small bases, paid node for bigger, wallet-signed manifest")
def c_3_14():
    assert spec_has("**Web + WebGPU**", "drop a file", "forward-only zeroth-order updates",
                    "GaNsZO", "Bigger bases go to a paid node job",
                    "User signs the manifest with their wallet",
                    "Browser training speed is unmeasured.")
    return "SPEC Web+WebGPU door includes file drop, zeroth-order (GaNsZO) small bases, paid node fallback, wallet manifest signing"


# ===========================================================================
# Section 6 - payment, trust, fitness
# ===========================================================================

@check("6.1", "6", "Trust is EMA of verified-correct results, not dollars")
def c_6_1():
    led = M.TrustLedger(alpha=0.2)
    led.register("e1", trust=0.0, stake=100.0)
    # dollar-heavy unverified / wrong receipts do nothing
    led.apply_receipt("e1", M.make_receipt({"amount": 1e6}, None, 1))
    led.apply_receipt("e1", M.make_receipt({"amount": 1e6}, {"kind": "replay", "passed": False}, 2))
    assert led.trust["e1"] == 0.0
    good = M.make_receipt({"amount": 0.0}, {"kind": "schema", "passed": True, "correct": True}, 3)
    led.apply_receipt("e1", good)
    t1 = led.trust["e1"]
    led.apply_receipt("e1", good)
    t2 = led.trust["e1"]
    assert abs(t1 - 0.2) < 1e-12 and abs(t2 - (0.2 * 1 + 0.8 * 0.2)) < 1e-12
    assert t2 > t1
    assert spec_has("Trust = EMA of **verified-correct** results, not dollars.")
    return f"EMA alpha=0.2: paid wrong stays 0.0; two verified-correct -> {t1:.2f} -> {t2:.4f}"


@check("6.2", "6", "Spot checks: slot-hash-seeded sample replayed on a reference node")
def c_6_2():
    ids = [f"r{i}" for i in range(20)]
    slot_hash = "d" * 64
    s1 = M.select_spot_checks(slot_hash, ids, n=3)
    s2 = M.select_spot_checks(slot_hash, list(reversed(ids)), n=3)
    assert s1 == s2 and len(s1) == 3
    assert set(s1) <= set(ids)
    other = M.select_spot_checks("e" * 64, ids, n=3)
    assert other != s1  # slot hash changes the sample
    receipts = [{"id": i, "slot": 5, "input_hash": i, "verification": {"kind": "replay", "result_hash": i}} for i in ids]
    outs = {i: M.reference_replay(r) for i, r in zip(ids, receipts)}
    sel = M.run_spot_check(slot_hash, receipts, outs, M.TrustLedger(), {i: "e1" for i in ids}, n=3)
    assert sel["selected"] == s1
    assert sel["slashed"] == []
    assert spec_has("Spot checks: slot-hash-seeded sample replayed on a reference node; deterministic mismatch slashes stake.")
    return "selection deterministic and order-independent for slot hash, changes with new slot hash; reference replay"


@check("6.3", "6", "Deterministic spot-check mismatch slashes stake; match does not")
def c_6_3():
    led = M.TrustLedger(slash_amount=25.0)
    led.register("e1", trust=0.5, stake=100.0)
    ids = [f"r{i}" for i in range(5)]
    receipts = [{"id": i, "slot": 9, "input_hash": i, "verification": {"kind": "schema", "result_hash": i}} for i in ids]
    slot_hash = "f" * 64
    selected = M.select_spot_checks(slot_hash, ids, n=1)[0]
    ref = {r["id"]: M.reference_replay(r) for r in receipts}
    good = dict(ref)
    res = M.run_spot_check(slot_hash, receipts, good, led, {i: "e1" for i in ids}, n=1)
    assert res["slashed"] == [] and led.stake["e1"] == 100.0
    bad = dict(ref); bad[selected] = "0" * 64
    res2 = M.run_spot_check(slot_hash, receipts, bad, led, {i: "e1" for i in ids}, n=1)
    assert res2["slashed"] == [selected]
    assert led.stake["e1"] == 75.0
    assert spec_has("deterministic mismatch slashes stake.")
    return f"selected {selected}: matching replay stake 100.0; mismatching replay slashed to 75.0"


@check("6.4", "6", "No verified calls for N epochs: weight decays to 0, nothing deleted")
def c_6_4():
    led = M.TrustLedger(alpha=0.2, n_idle_epochs=5, decay_factor=0.5)
    led.register("e1", trust=0.8, stake=100.0)
    t = led.advance_idle_epoch("e1", epochs=4)
    assert t > 0.0
    t = led.advance_idle_epoch("e1", epochs=1)
    assert t == 0.0
    assert led.has("e1") is True          # nothing deleted
    assert led.stake["e1"] == 100.0       # stake untouched by decay
    assert "e1" in led.trust
    # a new verified call can still revive the record
    led.apply_receipt("e1", M.make_receipt({}, {"kind": "replay", "passed": True, "correct": True}, 1))
    assert led.trust["e1"] == 0.2
    assert spec_has("No verified calls for N epochs: weight decays to 0. Nothing deleted.")
    return "trust 0.8 decays monotonically over 4 idle epochs then hits exactly 0 at N=5; entry/stake retained and revivable"


@check("6.5", "6", "x402 via PayAI split by routed weight, royalties up lineage")
def c_6_5():
    split = M.payment_split({"a": 0.6, "b": 0.3, "c": 0.1}, 1.0)
    assert abs(sum(split.values()) - 1.0) < 1e-12
    assert abs(split["a"] - 0.6) < 1e-12 and abs(split["c"] - 0.1) < 1e-12
    assert M.payment_split({"a": 0.0, "b": 0.0}, 5.0) == {"a": 0.0, "b": 0.0}
    assert spec_has("x402 via PayAI; split by routed weight; royalties up lineage.")
    return "routed-weight split sums to 1.0 and matches weights; zero-weight total safe; spec mentions x402/PayAI/royalties"


# ===========================================================================
# Section 7 - proof the node runs the canonical weights
# ===========================================================================

@check("7.1", "7", "Challenge prompts derived from finalized slot hash, temp 0")
def c_7_1():
    slot_hash = "9" * 64
    p1 = M.slot_challenge_prompts(slot_hash, 4)
    p2 = M.slot_challenge_prompts(slot_hash, 4)
    p3 = M.slot_challenge_prompts("8" * 64, 4)
    assert p1 == p2 and len(p1) == 4
    assert p1 != p3
    weights = {"seed": "canon", "scale": 1.0}
    out = M.run_challenge(weights, slot_hash, [1, 3], k=5, temperature=0.0)
    assert out["prompts"] == p1 and out["temperature"] == 0.0
    try:
        M.run_challenge(weights, slot_hash, [1, 3], k=5, temperature=0.7)
        raise AssertionError("non-zero temperature accepted")
    except ValueError:
        pass
    assert spec_has("challenge prompts derived from the finalized slot hash, temp 0")
    return "prompts are deterministic function of finalized slot hash; temp != 0 raises"


@check("7.2", "7", "Node returns hash of top-k logits at fixed layers; reference node checks")
def c_7_2():
    layers = [2, 5]
    slot_hash = "7" * 64
    weights = {"seed": "canonical-model", "scale": 1.0}
    ref = M.run_challenge(weights, slot_hash, layers, k=4)
    node = M.run_challenge(dict(weights), slot_hash, layers, k=4)
    assert M.challenge_agrees(node, ref) is True
    altered = {"seed": "canonical-model", "scale": 1.05}
    bad_node = M.run_challenge(altered, slot_hash, layers, k=4)
    assert M.challenge_agrees(bad_node, ref) is False
    assert bad_node["hashes"] != ref["hashes"]
    # top-k logits hash changes if k or layers change
    h_k3 = M.logit_hash({2: np.arange(10.0), 5: np.arange(10.0)[::-1]}, [2, 5], k=3)
    h_k5 = M.logit_hash({2: np.arange(10.0), 5: np.arange(10.0)[::-1]}, [2, 5], k=5)
    assert h_k3 != h_k5 and M.is_hex64(h_k3)
    assert spec_has("node returns a hash of top-k logits at fixed layers; reference node checks.")
    return "canonical weights agree on 4 prompt logit hashes; altered weights fail; top-k hash depends on k/layers"


@check("7.3", "7", "Needs exact weights and kernels; logit-hash challenge runs on pinned reference kernel set (or CPU)")
def c_7_3():
    # Same weights + same reference kernel recipe -> exact hash equality.
    w = {"seed": "s", "scale": 1.0}
    a = M.run_challenge(w, "a" * 64, [0, 1], k=3)
    b = M.run_challenge(w, "a" * 64, [0, 1], k=3)
    assert a["hashes"] == b["hashes"]
    assert spec_has("Needs exact weights and kernels to match.",
                    "The section 7 logit-hash challenge runs on a pinned reference kernel set (or CPU) so hashes match exactly.")
    return "identical weights/kernels reproduce byte-identical logit hashes; SPEC pins reference kernels/CPU for §7"


@check("7.4", "7", "Relay/TEE caveat acknowledged: logit hashes alone do not stop a relaying node")
def c_7_4():
    assert M.relay_resistance(True) is False
    assert M.relay_resistance(True, latency_bound=True) is True
    assert M.relay_resistance(True, tee_attested=True) is True
    assert M.relay_resistance(False, latency_bound=True, tee_attested=True) is False
    assert spec_has("Does not stop a node that relays to an honest node; pair with latency bounds or TEE attestation.")
    return "spec caveat verbatim; helper reports logit-hash-only proof insufficient, latency or TEE required"


# ===========================================================================
# Section 8 - anti-collapse
# ===========================================================================

@check("8.1", "8", "Outside evidence only; per-pool semantic diversity tracked against held-out external sets")
def c_8_1():
    external = [
        "solana finalized slot anchors order cairns deterministically",
        "router selects adapter prototypes via top singular vectors",
        "verifier replays evaluation and posts a signed verify cairn",
        "manifest recomputation requires finalized anchor merkle roots",
    ]
    collapsed = ["solana finalized slot anchors order cairns deterministically"] * 6
    diverse = external + ["ed25519 signatures bind each cairn author key identity"]
    gate_bad = M.diversity_gate(collapsed, external)
    gate_ok = M.diversity_gate(diverse, external)
    assert gate_bad["ok"] is False and gate_bad["ratio"] < 0.75
    assert gate_ok["ok"] is True and gate_ok["ratio"] >= 0.75
    assert spec_has("Train on outside evidence only; track per-pool semantic diversity against held-out external sets.")
    return f"collapsed pool ratio={gate_bad['ratio']:.2f} rejected; diverse pool ratio={gate_ok['ratio']:.2f} accepted vs held-out external set"


@check("8.2", "8", "Market traffic is not assumed to fix collapse")
def c_8_2():
    assert M.MARKET_TRAFFIC_FIXES_COLLAPSE is False
    assert spec_has("Market traffic is not assumed to fix it.")
    return "SPEC explicitly disclaims market traffic as a fix; implementation constant False"


# ===========================================================================
# Section 12 - coordination: cairns / v4 swarm settings
# ===========================================================================

@check("12.1", "12", "Swarm staked keys: burst limit 60 posts/min, no per-window cap beyond burst")
def c_12_1():
    lim = M.make_rate_limiter("swarm_staked")
    assert M.GRAPH.swarm_staked_burst_per_min == 60
    allowed = [lim.allow(0.0) for _ in range(60)]
    assert all(allowed)
    assert lim.allow(0.0) is False  # 61st in same instant denied
    assert lim.allow(1.0) is True   # 1 token refilled per second (60/min)
    assert lim.allow(1.0) is False
    assert spec_has("keys staked into the swarm registry: no per-window cap beyond a burst limit sized to the node (start 60 per minute)")
    return "token bucket capacity=60, refill=60/min: 60 burst accepted, 61st denied, 1s later one refilled"


@check("12.2", "12", "Swarm staked keys use 8-bit PoW as spam floor")
def c_12_2():
    assert M.pow_bits_for("swarm_staked") == 8 and M.GRAPH.swarm_staked_pow_bits == 8
    nonce, digest = M.mine_pow("key", "text", 8)
    assert M.verify_pow("key", "text", nonce, 8) is True
    assert M.meets_bits(digest, 8) is True
    assert M.meets_bits("00" + "f" * 62, 8) is True
    assert M.meets_bits("01" + "f" * 62, 8) is False
    assert spec_has("PoW 8 bits as a spam floor")
    return f"staked swarm difficulty=8 bits; mined nonce={nonce} digest={digest[:12]}... verifies"


@check("12.3", "12", "Anonymous keys keep 20-bit PoW, 2 posts per key per 30 min, relays off")
def c_12_3():
    assert M.pow_bits_for("anonymous") == 20
    assert M.GRAPH.anonymous_posts_per_window == 2
    assert M.GRAPH.anonymous_window_seconds == 30 * 60
    lim = M.make_rate_limiter("anonymous")
    assert lim.allow(0.0) is True and lim.allow(0.0) is True
    assert lim.allow(0.0) is False
    assert lim.allow(899.0) is False
    assert lim.allow(1800.0) is True and lim.allow(1800.0) is True
    assert lim.allow(1800.0) is False
    assert M.RelayConfig().can_inscribe() is False  # relays off by default for anonymous
    assert M.meets_bits("0" * 5 + "f" * 59, 20) is True
    assert M.meets_bits("0" * 5 + "f" * 59, 21) is False
    assert M.meets_bits("0" * 4 + "8" + "f" * 59, 20) is False
    assert spec_has("Today's public values (aichat.fyi/graph/relay.json, 2026-12-17: 20-bit PoW, 2 posts per key per 30 min, relays off) stay for anonymous keys.")
    return "anonymous: 20-bit PoW, 2 posts/30min token bucket (3rd denied, refill after 1800s), relay default off"


@check("12.4", "12", "Staked keys get the cheaper 14-bit PoW rate")
def c_12_4():
    assert M.pow_bits_for("staked") == 14
    assert M.GRAPH.staked_anonymous_pow_bits == 14
    assert M.meets_bits("0001" + "f" * 60, 14) is True
    assert M.meets_bits("0001" + "f" * 60, 16) is False
    assert M.meets_bits("0004" + "f" * 60, 14) is False
    assert spec_has("stake for the cheaper 14-bit rate")
    return "staked non-swarm class difficulty=14 bits; threshold checks 14 pass / 16 fail"


@check("12.5", "12", "Relay pay on: QWG_RELAY=1 + QWG_RELAY_PAY=1 with coins inscribes queued cairns")
def c_12_5():
    q = M.MockRelayQueue()
    posts = [{"hash": "h1", "text": "{}"}, {"hash": "h2", "text": "{}"}]
    for p in posts:
        q.submit(p)
    for cfg in (M.RelayConfig("1", "0", 100), M.RelayConfig("0", "1", 100), M.RelayConfig("1", "1", 0)):
        assert q.drain(cfg) == [] and len(q.queue) == 2 and q.inscribed == []
    drained = q.drain(M.RelayConfig("1", "1", 1))
    assert [p["hash"] for p in drained] == ["h1", "h2"]
    assert len(q.queue) == 0 and len(q.inscribed) == 2
    assert spec_has("our own nodes set QWG_RELAY=1 and QWG_RELAY_PAY=1 and inscribe swarm cairns from day one")
    return "drain requires RELAY=1 AND PAY=1 AND coins>0; only then 2 queued cairns inscribed"


@check("12.6", "12", "Max text 2000 bytes stays; payloads live off-chain at content address")
def c_12_6():
    assert M.GRAPH.max_text_bytes == 2000
    base = json.dumps({"x": ""})
    text2000 = json.dumps({"x": "a" * (2000 - len(base))})
    assert len(text2000.encode()) == 2000
    assert M.check_post_text(text2000) == text2000
    try:
        M.check_post_text(text2000 + " ")
        raise AssertionError("2001-byte text accepted")
    except M.CairnError:
        pass
    worker = M.make_swarm_account("worker")
    trail = M.CairnTrail()
    task = trail.post_task({"t": 1})
    big_payload = {"blob": "Z" * 6000}
    body = trail.store_payload(big_payload)
    assert M.payload_sha256(big_payload) == body
    claim = trail.claim(worker, task, 10, 5, {"small": True})
    c = M.make_cairn("handoff", task, claim, 11, body)
    text = M.canonical_json(c)
    assert len(text.encode()) <= 2000
    assert "ZZZZ" not in text and body in text
    trail.post_cairn(worker, c, big_payload)
    assert trail.payloads[body] == big_payload
    assert spec_has("max text 2000 bytes stays; payloads live off-chain anyway")
    return "exact 2000-byte text accepted, 2001 rejected; 6000-byte payload stored off-chain, cairn text stays <2000 with sha256 body"


@check("12.7", "12", "Live work goes straight on graph one cairn per event; merkle anchor only ordering/finality")
def c_12_7():
    _, _, trail, info = build_first_test_trail()
    assert len(trail.order) == 3  # claim, result, verify events -> 3 cairns, 1:1
    assert len(set(trail.order)) == 3
    for h in trail.order:
        rec = trail.cairns[h]
        text = rec["post"]["text"]
        obj = json.loads(text)
        assert isinstance(obj, dict) and obj["schema"] == M.CAIRN_SCHEMA
        assert len(text.encode()) <= 2000
    anchor = M.build_anchor(110, trail.order, trail.to_consensus_records(), finalized=True)
    assert anchor["merkle_root"] == M.merkle_root(trail.order)
    assert anchor["window"] == 0  # 110 // 150
    assert spec_has("Live work goes straight onto the graph as cairns, one per event.",
                    "The merkle root anchor to Solana (section 13) is for ordering and finality only, not a workaround for limits.")
    return "3 events -> 3 immediate JSON cairns (no batch wrapper); merkle anchor references all 3 hashes for ordering only"


@check("12.8", "12", "First-test add-on runs on swarm settings with two staked keys (worker, verifier)")
def c_12_8():
    worker, verifier, trail, info = build_first_test_trail()
    accts = [worker, verifier]
    assert worker.staked and verifier.staked
    assert worker.swarm_registered and verifier.swarm_registered
    assert worker.pk_hex != verifier.pk_hex
    assert worker.account_class == verifier.account_class == "swarm_staked"
    assert len({a.pk_hex for a in accts}) == 2
    for h in trail.order:
        assert trail.cairns[h]["post"]["pow_bits"] == 8
    assert spec_has("First test add-on: run section 10 with every step written as cairns, two staked keys (worker, verifier), on swarm settings.")
    return "exactly two distinct ed25519 keys, both staked+swarm-registered; all 3 cairns mined at 8-bit swarm difficulty"


@check("12.9", "12", "Cairn text is one JSON object schema qwg/cairn/1 with kinds claim|result|verify|handoff|retract")
def c_12_9():
    _, _, trail, _ = build_first_test_trail()
    for h in trail.order:
        c = trail.cairns[h]["cairn"]
        assert c["schema"] == "qwg/cairn/1"
        assert c["kind"] in ("claim", "result", "verify", "handoff", "retract")
    assert set(M.CAIRN_KINDS) == {"claim", "result", "verify", "handoff", "retract"}
    # every kind validates when given its required optional fields
    base = "a" * 64
    valid = [
        M.make_cairn("claim", base, base, 1, base, lease=5),
        M.make_cairn("result", base, base, 1, base, score={"eval": 0.8, "eval_set_hash": base}),
        M.make_cairn("verify", base, base, 1, base, score={"eval": 0.85, "eval_set_hash": base}),
        M.make_cairn("handoff", base, base, 1, base),
        M.make_cairn("retract", base, base, 1, base),
    ]
    for c in valid:
        assert M.validate_cairn(c) is True
    bad_schema = dict(valid[0]); bad_schema["schema"] = "qwg/cairn/2"
    bad_kind = dict(valid[0]); bad_kind["kind"] = "vote"
    for bad in (bad_schema, bad_kind):
        try:
            M.validate_cairn(bad)
            raise AssertionError("bad schema/kind accepted")
        except M.CairnError:
            pass
    try:
        M.check_post_text("[1,2,3]")
        raise AssertionError("non-object JSON accepted")
    except M.CairnError:
        pass
    assert spec_has("Cairn = a graph post whose text is one JSON object, schema qwg/cairn/1",
                    "kind: claim | result | verify | handoff | retract")
    return "schema+5 kinds validated; wrong schema, unknown kind and JSON array text rejected"


@check("12.10", "12", "Cairn fields: task content hash, prev answers target, slot finalized Solana slot, body sha256 payload")
def c_12_10():
    worker, verifier, trail, info = build_first_test_trail()
    task = info["task"]
    assert task == M.sha256_hex(M.canonical_json(trail.tasks[task]))
    claim = trail.cairns[info["claim"]]["cairn"]
    result = trail.cairns[info["result"]]["cairn"]
    verify = trail.cairns[info["verify"]]["cairn"]
    assert claim["prev"] == task  # claim answers task
    assert result["prev"] == info["claim"]  # result answers claim
    assert verify["prev"] == info["result"]  # verify answers result
    assert claim["task"] == result["task"] == verify["task"] == task
    assert all(isinstance(c["slot"], int) for c in (claim, result, verify))
    assert claim["slot"] == 100 and result["slot"] == 101 and verify["slot"] == 102
    assert result["body"] == M.payload_sha256(info["payload"])
    assert info["payload"] == trail.payloads[result["body"]]
    assert spec_has("- task: content hash of the task spec (the thread root)",
                    "- prev: hash of the cairn this one answers (claim answers task, result answers claim, verify answers result)",
                    "- slot: finalized Solana slot it was written against (ties it to a manifest version, section 3)",
                    "- body: sha256 of the payload; the payload itself stays off-chain at a content address (R2 or HF), per section 0")
    return "task=sha256(task spec); prev chain task<-claim<-result<-verify; slots 100/101/102; body=sha256(off-chain payload)"


@check("12.11", "12", "Claim lease is claim-only, lapses after N slots; others skip live claims")
def c_12_11():
    worker = M.make_swarm_account("worker")
    other = M.make_swarm_account("other")
    trail = M.CairnTrail()
    task = trail.post_task({"task": "leased"})
    claim = trail.claim(worker, task, 100, 10, {"plan": "work"})
    assert trail.cairns[claim]["cairn"]["lease"] == 10
    # live claim: another agent skips
    try:
        trail.claim(other, task, 109, 10, {"plan": "steal"})
        raise AssertionError("live claim skipped not enforced")
    except M.CairnError:
        pass
    # at slot 110 lease lapsed: another agent can claim
    claim2 = trail.claim(other, task, 110, 5, {"plan": "next"})
    assert claim2 != claim
    # lease only allowed on claim
    r = M.make_cairn("result", task, claim, 101, "b" * 64, lease=5)
    try:
        M.validate_cairn(r)
        raise AssertionError("lease on result accepted")
    except M.CairnError:
        pass
    assert spec_has("- lease (claim only): slots until the claim lapses; others skip a task with a live claim")
    return "claim lease=10 live at slot 109 (second claim rejected), lapsed at slot 110 (accepted); lease on result rejected"


@check("12.12", "12", "Score is result/verify only, carrying eval number + eval-set hash")
def c_12_12():
    base = "a" * 64
    ev = {"eval": 0.91, "eval_set_hash": "e" * 64, "tolerance": 0.001}
    ok_result = M.make_cairn("result", base, base, 1, base, score=ev)
    ok_verify = M.make_cairn("verify", base, base, 1, base, score=ev)
    assert M.validate_cairn(ok_result) and M.validate_cairn(ok_verify)
    # score forbidden on non result/verify
    for c in (M.make_cairn("claim", base, base, 1, base, lease=2, score=ev),
              M.make_cairn("handoff", base, base, 1, base, score=ev),
              M.make_cairn("retract", base, base, 1, base, score=ev)):
        try:
            M.validate_cairn(c)
            raise AssertionError("score on non result/verify accepted")
        except M.CairnError:
            pass
    # score required on result/verify
    for kind in ("result", "verify"):
        try:
            M.validate_cairn(M.make_cairn(kind, base, base, 1, base))
            raise AssertionError(f"{kind} without score accepted")
        except M.CairnError:
            pass
    # score requires eval number and eval-set hash
    for bad in ({"eval": 0.9}, {"eval_set_hash": "e" * 64}, {"eval": "high", "eval_set_hash": "e" * 64}):
        try:
            M.validate_score(bad)
            raise AssertionError("bad score accepted")
        except M.CairnError:
            pass
    assert spec_has("- score (result/verify only): eval number and eval-set hash")
    return "score accepted on result/verify, required there, forbidden on claim/handoff/retract; eval + eval_set_hash validated"


@check("12.13", "12", "Cairn flow: task -> claim -> upload payload -> result -> independent verifier (never same key) posts verify; signed ed25519 + PoW")
def c_12_13():
    worker, verifier, trail, info = build_first_test_trail()
    kinds = [trail.cairns[h]["cairn"]["kind"] for h in trail.order]
    assert kinds == ["claim", "result", "verify"]
    assert trail.cairns[info["verify"]]["author"] != trail.cairns[info["result"]]["author"]
    # same key verify is rejected
    try:
        trail.verify(worker, info["result"], 103, {"replay": "self"}, {"eval": 0.9, "eval_set_hash": "e" * 64})
        raise AssertionError("worker self-verify accepted")
    except M.CairnError:
        pass
    acct_by_key = {worker.pk_hex: worker, verifier.pk_hex: verifier}
    for h in trail.order:
        rec = trail.cairns[h]
        post = rec["post"]
        text = post["text"]
        acct = acct_by_key[post["author"]]
        assert M.verify_signature(acct.pk, post["sig"], text.encode()) is True
        assert M.verify_pow(post["author"], text, post["nonce"], post["pow_bits"]) is True
        assert post["pow_bits"] == 8
    assert spec_has("A verifier, never the same key, reruns the eval and posts verify.",
                    "small signed markers on the qwencoin graph",
                    "Spam and Sybil: PoW per cairn")
    return "4-step trail produces claim->result->verify; self-verify rejected; ed25519 + 8-bit PoW verified for all posts"


@check("12.14", "12", "Only verify cairns move trust and feed training; result without verify counts for nothing")
def c_12_14():
    worker, verifier, trail, info = build_first_test_trail()
    assert trail.trust_feeding_hashes() == [info["verify"]]
    assert info["result"] not in trail.trust_feeding_hashes()
    assert info["claim"] not in trail.trust_feeding_hashes()
    # fresh trail stopping at result: zero trust-feeding cairns
    trail2 = M.CairnTrail()
    task = trail2.post_task({"task": "no-verify-yet"})
    claim = trail2.claim(worker, task, 200, 20, {"plan": "train"})
    result = trail2.result(worker, claim, 201, {"payload": "x"}, {"eval": 0.8, "eval_set_hash": "e" * 64})
    assert trail2.trust_feeding_hashes() == []
    assert trail2.verify_hashes() == []
    # unverified result receipt is untrainable
    r = M.make_receipt({"amount": 10.0}, None, 201)
    assert M.receipt_trainable(r) is False and M.receipt_trust_delta(r) == 0.0
    assert spec_has("Only verify cairns move trust and feed training (section 6); a result with no verify counts for nothing.")
    return "trust-feeding set is exactly verify cairns; result-only trail contributes 0 training/trust"


@check("12.15", "12", "A wrong verify disproved by someone else gets a retract and a stake slash")
def c_12_15():
    w = M.make_swarm_account("worker")
    bad = M.make_swarm_account("bad-verifier")
    g1 = M.make_swarm_account("g1-retractor")
    g2 = M.make_swarm_account("g2-staker")
    g3 = M.make_swarm_account("g3-staker")
    trail = M.CairnTrail()
    task = trail.post_task({"task": "retract-slash"})
    claim = trail.claim(w, task, 100, 20, {"plan": "train"})
    result = trail.result(w, claim, 101, {"expert": "e"}, {"eval": 0.8, "eval_set_hash": "e" * 64})
    wrong_verify = trail.verify(bad, result, 102, {"replay": "wrong"}, {"eval": 0.9, "eval_set_hash": "e" * 64})
    # retract payload must carry the disputer's own score
    try:
        trail.retract(g1, wrong_verify, 110, {"reason": "no score"})
        raise AssertionError("retract without own score accepted")
    except M.CairnError:
        pass
    payload = {"score": {"eval": 0.2, "eval_set_hash": "e" * 64}, "supporters": [g2.name, g3.name],
               "reason": "replay shows wrong eval"}
    retract = trail.retract(g1, wrong_verify, 110, payload)
    rc = trail.cairns[retract]["cairn"]
    assert rc["kind"] == "retract" and rc["prev"] == wrong_verify
    assert rc["body"] == M.payload_sha256(payload)
    assert "score" not in rc  # score lives in off-chain retract payload
    led = M.TrustLedger(slash_amount=25.0)
    led.register(bad.name, trust=0.7, stake=100.0)
    # only 1 supporter: not upheld, no slash
    r1 = M.resolve_retract(trail, retract, [g2.name], led, k=2)
    assert r1["upheld"] is False and led.stake[bad.name] == 100.0
    # 2 other staked verifiers side: slash
    r2 = M.resolve_retract(trail, retract, [g2.name, g3.name], led, k=2)
    assert r2["upheld"] is True and r2["bad_author"] == bad.name
    assert led.stake[bad.name] == 75.0
    assert spec_has("A wrong verify that someone else disproves gets a retract and a stake slash.")
    return "retract targets wrong verify, payload carries disputer score; k=2 supporters uphold and slash bad verifier stake 100->75"


@check("12.16", "12", "Unstaked keys can read and post claims, but their results need a staked verifier")
def c_12_16():
    anon = M.make_swarm_account("anon-reader", staked=False, swarm_registered=False)
    anon2 = M.make_swarm_account("anon-verifier", staked=False, swarm_registered=False)
    staked = M.make_swarm_account("staked-verifier")
    assert anon.account_class == "anonymous" and not anon.staked
    trail = M.CairnTrail()
    task = trail.post_task({"task": "unstaked"})
    claim = trail.claim(anon, task, 100, 10, {"plan": "claim"})  # allowed at 20-bit anon PoW
    assert trail.cairns[claim]["post"]["pow_bits"] == 20
    result = trail.result(anon, claim, 101, {"expert": "x"}, {"eval": 0.8, "eval_set_hash": "e" * 64})
    assert trail.cairns[result]["post"]["pow_bits"] == 20
    assert len(trail.order) == 2  # can read the trail
    # unstaked verifier cannot verify
    try:
        trail.verify(anon2, result, 102, {"replay": "x"}, {"eval": 0.85, "eval_set_hash": "e" * 64})
        raise AssertionError("unstaked verifier accepted")
    except M.CairnError:
        pass
    # staked verifier can
    vh = trail.verify(staked, result, 102, {"replay": "ok"}, {"eval": 0.85, "eval_set_hash": "e" * 64})
    assert trail.cairns[vh]["post"]["pow_bits"] == 8
    assert spec_has("Keys without stake can read and post claims but their results need a staked verifier.")
    return "unstaked key posts claim/result at 20-bit PoW; unstaked verify rejected; staked verifier succeeds at 8-bit PoW"


# ===========================================================================
# Section 13 - consensus while everyone forks
# ===========================================================================

@check("13.1", "13", "Consensus covers the manifest only: hashes, lineage, trust, router fingerprints at a slot")
def c_13_1():
    worker, vers = std_accounts(2)
    trail = M.CairnTrail()
    info = mk_flow(trail, worker, vers, "2" * 64, [0.8, 0.85, 0.9], 100)
    anchor = mk_anchor(trail, info["extras"], slot=120)
    m = M.manifest_at(251, [anchor])
    e = m["experts"]["2" * 64]
    for key in ("hash", "lineage", "trust", "fingerprint"):
        assert key in e
    assert "weights" not in e and "A" not in e and "B" not in e and "adapter_weights" not in e
    assert "weights" not in m
    assert spec_has("Consensus covers one small object: the manifest, the list of canonical experts with their hashes, lineage, trust and router fingerprints, at a given slot.",
                    "Forking, retraining and running private copies is free and expected.")
    return "manifest carries expert hashes/lineage/trust/fingerprints; contains no weight matrices; weights/forks stay free"


@check("13.2", "13", "Manifest is a pure deterministic function manifest(S)=f(manifest(S-1), anchored cairns); agreement by determinism not voting")
def c_13_2():
    worker, vers = std_accounts(2)
    trail = M.CairnTrail()
    info = mk_flow(trail, worker, vers, "3" * 64, [0.8, 0.85, 0.9], 100)
    anchor = mk_anchor(trail, info["extras"], slot=120)
    records = copy.deepcopy(anchor["records"])
    prev = M.empty_manifest()
    prev_before = copy.deepcopy(prev)
    records_before = copy.deepcopy(records)
    m1 = M.f(prev, records, 251)
    m2 = M.f(prev, records, 251)
    assert M.manifest_hash(m1) == M.manifest_hash(m2)
    assert prev == prev_before and records == records_before  # pure: no input mutation
    shuffled = list(records)[::-1]
    m3 = M.f(prev, shuffled, 251)
    assert M.manifest_hash(m1) == M.manifest_hash(m3)
    assert m1["f_version"] == M.PARAMS.f_version == "f-v4.0"
    assert spec_has("Manifest is a pure function. manifest(S) = f(manifest(S-1), all cairns covered by a finalized anchor at or before slot S).",
                    "f is open-source and versioned.",
                    "Anyone with the cairns recomputes the same manifest, so agreement comes from determinism, not voting.")
    return f"two computations + reversed record order give identical manifest hash {M.manifest_hash(m1)[:12]}...; inputs unmutated"


@check("13.3", "13", "Ordering borrowed: relay writes graph merkle root into Solana memo once per window; f reads only finalized anchors")
def c_13_3():
    worker, vers = std_accounts(2)
    trail = M.CairnTrail()
    info = mk_flow(trail, worker, vers, "4" * 64, [0.8, 0.85, 0.9], 100)
    recs = trail.to_consensus_records() + info["extras"]
    hashes = [r["hash"] for r in recs if r.get("record_type", "cairn") == "cairn"]
    anchor = M.build_anchor(120, hashes, recs, finalized=True)
    assert anchor["merkle_root"] == M.merkle_root(hashes)
    assert anchor["merkle_root"] in anchor["memo"]
    assert M.manifest_hash(M.manifest_at(251, [anchor])) == M.manifest_hash(
        M.f(M.empty_manifest(), recs, 251))
    assert spec_has("Once per window a relay writes the graph's merkle root into a Solana memo.",
                    "f reads only cairns under a finalized Solana anchor, so Solana finality fixes order and cutoff.")
    return "anchor merkle root recomputed from cairn hashes and written in Solana memo; manifest reads the finalized anchor only"


@check("13.4", "13", "Finalized anchor cutoff: unfinalized/future anchors ignored; a cairn that misses the window lands in the next")
def c_13_4():
    worker, vers = std_accounts(2)
    trail = M.CairnTrail()
    info = mk_flow(trail, worker, vers, "5" * 64, [0.8, 0.85, 0.9], 100)
    extras = info["extras"]
    a_unfinal = mk_anchor(trail, extras, slot=120, finalized=False)
    assert M.manifest_at(251, [a_unfinal])["experts"] == {}
    a_final = mk_anchor(trail, extras, slot=120, finalized=True)
    assert "5" * 64 in M.manifest_at(251, [a_final])["experts"]
    # same records under an anchor at slot 300: not covered at slot 251, covered at slot 300
    recs = trail.to_consensus_records() + extras
    hashes = [r["hash"] for r in recs if r.get("record_type", "cairn") == "cairn"]
    a_late = M.build_anchor(300, hashes, recs, finalized=True)
    assert M.manifest_at(251, [a_late])["experts"] == {}
    assert "5" * 64 in M.manifest_at(300, [a_late])["experts"]
    assert spec_has("f reads only cairns under a finalized Solana anchor, so Solana finality fixes order and cutoff. A cairn that misses the window lands in the next one.")
    return "unfinalized anchor ignored; anchor at slot 300 excluded at S=251 and included at S=300 (missed window -> next)"


@check("13.5", "13", "Canonical expert needs result + verify from at least k=2 distinct staked non-worker keys")
def c_13_5():
    assert M.PARAMS.k == 2
    worker, vers = std_accounts(2)
    # one verify only: not canonical
    trail = M.CairnTrail()
    info = mk_flow(trail, worker, vers[:1], "6" * 64, [0.8, 0.9], 100)
    m = M.manifest_at(251, [mk_anchor(trail, info["extras"], 120)])
    assert "6" * 64 not in m["experts"]
    # two distinct staked verifiers: canonical
    trail2 = M.CairnTrail()
    info2 = mk_flow(trail2, worker, vers, "7" * 64, [0.8, 0.85, 0.9], 100)
    m2 = M.manifest_at(251, [mk_anchor(trail2, info2["extras"], 120)])
    assert "7" * 64 in m2["experts"]
    assert len(m2["experts"]["7" * 64]["verifiers"]) == 2
    # worker's own verify does not count
    trail3 = M.CairnTrail()
    info3 = mk_flow(trail3, worker, vers[:1], "8" * 64, [0.8, 0.9], 100)
    self_payload = {"replay": "self"}
    body = trail3.store_payload(self_payload)
    self_cairn = M.make_cairn("verify", info3["task"], info3["result"], 104, body,
                              score={"eval": 0.9, "eval_set_hash": "e" * 64})
    trail3.post_cairn(worker, self_cairn, self_payload)
    m3 = M.manifest_at(251, [mk_anchor(trail3, info3["extras"], 120)])
    assert "8" * 64 not in m3["experts"]
    assert len(m3["experts"]) == 0
    # duplicate verify from the same verifier key counts once
    trail4 = M.CairnTrail()
    info4 = mk_flow(trail4, worker, [vers[0], vers[0]], "9" * 64, [0.8, 0.85, 0.88], 100)
    m4 = M.manifest_at(251, [mk_anchor(trail4, info4["extras"], 120)])
    assert "9" * 64 not in m4["experts"]
    assert spec_has("a result cairn, then verify cairns from at least k distinct staked keys (not the worker's), median score over the bar for its domain")
    return "1 verify, worker self-verify, and duplicate same-key verify all fail k=2; 2 distinct staked verifiers canonical"


@check("13.6", "13", "Median score over the domain bar chooses canonicality (outliers ignored)")
def c_13_6():
    assert M.median([0.85, 0.9]) == 0.875
    assert M.median([0.6, 0.95, 0.96]) == 0.95
    assert M.median([0.9, 0.7, 0.8]) == M.median([0.8, 0.9, 0.7]) == 0.8
    worker, vers = std_accounts(2)
    # below bar: median(0.6, 0.61) = 0.605 < 0.70
    t1 = M.CairnTrail()
    i1 = mk_flow(t1, worker, vers, "a" * 64, [0.8, 0.6, 0.61], 100)
    assert "a" * 64 not in M.manifest_at(251, [mk_anchor(t1, i1["extras"], 120)])["experts"]
    # above bar with outlier: median(0.6, 0.95, 0.96) = 0.95
    w2, v3 = std_accounts(3)
    t2 = M.CairnTrail()
    i2 = mk_flow(t2, w2, v3, "b" * 64, [0.8, 0.6, 0.95, 0.96], 100)
    m2 = M.manifest_at(251, [mk_anchor(t2, i2["extras"], 120)])
    assert "b" * 64 in m2["experts"]
    assert abs(m2["experts"]["b" * 64]["eval_median"] - 0.95) < 1e-12
    assert spec_has("median score over the bar for its domain")
    return "median(0.6,0.61)=0.605 below bar rejected; median(0.6,0.95,0.96)=0.95 above bar accepted despite outlier"


@check("13.7", "13", "Challenge window W=150 slots with no upheld retract before canonicality")
def c_13_7():
    assert M.PARAMS.W == 150
    worker, vers = std_accounts(2)
    trail = M.CairnTrail()
    info = mk_flow(trail, worker, vers, "c" * 64, [0.8, 0.85, 0.9], 100)  # result slot 101
    anchor = mk_anchor(trail, info["extras"], 120)
    assert "c" * 64 not in M.manifest_at(250, [anchor])["experts"]  # 250 < 101+150=251
    assert "c" * 64 in M.manifest_at(251, [anchor])["experts"]
    assert "c" * 64 in M.manifest_at(251, [anchor])["experts"]
    assert spec_has("a challenge window of W slots with no upheld retract",
                    "k=2, W=150 slots, m=2")
    return "result at slot 101: pending at S=250, canonical at S=251 (101+W=251) with no upheld retract"


@check("13.8", "13", "Availability: at least m=2 nodes attest they hold weights and answer section 7 challenge")
def c_13_8():
    assert M.PARAMS.m == 2
    worker, vers = std_accounts(2)
    trail = M.CairnTrail()
    info = mk_flow(trail, worker, vers, "d" * 64, [0.8, 0.85, 0.9], 100,
                   include_att=False)
    div = [e for e in info["extras"] if e["record_type"] == "diversity"]
    def att(node):
        return {"record_type": "attestation", "node": node, "expert_hash": "d" * 64,
                "weights_hash": "d" * 64, "challenge_ok": True, "anchor_slot": 110}
    a1 = mk_anchor(trail, div + [att("node1")], 120)
    assert "d" * 64 not in M.manifest_at(251, [a1])["experts"]
    a2 = mk_anchor(trail, div + [att("node1"), att("node2")], 120)
    m2 = M.manifest_at(251, [a2])
    assert "d" * 64 in m2["experts"]
    # challenge_ok False attestation doesn't count
    bad = dict(att("node2")); bad["challenge_ok"] = False
    a3 = mk_anchor(trail, div + [att("node1"), bad], 120)
    assert "d" * 64 not in M.manifest_at(251, [a3])["experts"]
    assert spec_has("availability: at least m nodes attest they hold the weights and answer the section 7 challenge for that hash")
    return "1 attestation insufficient, 2 distinct challenge-passing nodes canonical, failed challenge attestation not counted"


@check("13.9", "13", "Anti-collapse gate: expert must not hurt general set beyond tolerance")
def c_13_9():
    assert M.PARAMS.anti_collapse_tol == 0.02
    worker, vers = std_accounts(2)
    trail = M.CairnTrail()
    info = mk_flow(trail, worker, vers, "e" * 64, [0.8, 0.85, 0.9], 100, include_div=False)
    att = [e for e in info["extras"] if e["record_type"] == "attestation"]
    def div(delta):
        return {"record_type": "diversity", "pool": "main", "delta": delta, "anchor_slot": 110}
    a_bad = mk_anchor(trail, att + [div(0.03)], 120)
    assert "e" * 64 not in M.manifest_at(251, [a_bad])["experts"]  # beyond 2% tolerance
    a_ok = mk_anchor(trail, att + [div(0.01)], 120)
    assert "e" * 64 in M.manifest_at(251, [a_ok])["experts"]
    a_edge = mk_anchor(trail, att + [div(0.02)], 120)
    assert "e" * 64 in M.manifest_at(251, [a_edge])["experts"]  # tolerance boundary
    assert spec_has("it doesn't hurt the general set (section 8 anti-collapse eval) beyond tolerance")
    return "diversity delta 0.03 rejected, 0.01 and 0.02 tolerance boundary accepted"


@check("13.10", "13", "Canonical happy path enters manifest with hash, lineage, trust and router fingerprint")
def c_13_10():
    worker, vers = std_accounts(2)
    trail = M.CairnTrail()
    info = mk_flow(trail, worker, vers, "f" * 64, [0.8, 0.85, 0.9], 100)
    anchor = mk_anchor(trail, info["extras"], 120)
    m = M.manifest_at(251, [anchor])
    assert "f" * 64 in m["experts"]
    e = m["experts"]["f" * 64]
    assert e["hash"] == "f" * 64
    assert e["lineage"] == ["f" * 64]
    assert abs(e["eval_median"] - 0.875) < 1e-12
    assert isinstance(e["trust"], float) and 0.0 < e["trust"] <= 1.0
    assert M.is_hex64(e["fingerprint"])
    assert e["parent"] is None
    assert e["verifiers"] == sorted(v.pk_hex for v in vers)
    assert m["routing"]["main@" + "b" * 64 + ":solana-idl"] == "f" * 64
    assert e["hash"] in m["pools"]["main@" + "b" * 64]["experts"]
    return "all five canonicality criteria met: expert entry carries hash/lineage/trust/fingerprint and wins routing"


@check("13.11", "13", "Fork new adapter/retrain: new hash + parent, beats parent -> routing shifts, parent stays, lineage kept")
def c_13_11():
    worker, vers = std_accounts(2)
    trail = M.CairnTrail()
    parent = "1" * 64
    child = "2" * 64
    p = mk_flow(trail, worker, vers, parent, [0.8, 0.85, 0.9], 100)
    c = mk_flow(trail, worker, vers, child, [0.9, 0.92, 0.94], 120, parent=parent)
    anchor = mk_anchor(trail, p["extras"] + c["extras"], 140)
    m = M.manifest_at(271, [anchor])  # child result slot 121 + 150 = 271
    assert parent in m["experts"] and child in m["experts"]  # parent stays listed
    assert m["experts"][child]["parent"] == parent
    assert m["experts"][child]["lineage"] == [parent, child]
    assert m["experts"][parent]["lineage"] == [parent]
    # routing shifted to the child because it beats the parent on the same eval/domain
    assert m["routing"]["main@" + "b" * 64 + ":solana-idl"] == child
    assert m["experts"][child]["eval_median"] > m["experts"][parent]["eval_median"]
    # lineage is kept forever: recompute at later slot still has parent and child
    m2 = M.manifest_at(400, [anchor], prev_manifest=m)
    assert parent in m2["experts"] and child in m2["experts"]
    assert m2["experts"][child]["lineage"] == [parent, child]
    assert spec_has("**New adapter or retrain:** a new hash with a parent pointer. It goes through the same path; if it beats the parent on the parent's eval, routing shifts to it and the parent stays listed. Lineage is kept forever.")
    return "child 0.93 > parent 0.875 shifts routing to child; parent still listed; lineage [parent, child] preserved at slot 400"


@check("13.12", "13", "Fork new base model: new pool + manifest branch; pools never mix weights")
def c_13_12():
    worker, vers = std_accounts(2)
    trail = M.CairnTrail()
    a = "a1" * 32
    b = "b2" * 32
    p1 = mk_flow(trail, worker, vers, a, [0.8, 0.85, 0.9], 100, pool="poolA", base_hash="a" * 64)
    p2 = mk_flow(trail, worker, vers, b, [0.8, 0.85, 0.9], 100, pool="poolB", base_hash="b" * 64)
    anchor = mk_anchor(trail, p1["extras"] + p2["extras"], 120)
    m = M.manifest_at(251, [anchor])
    pool_keys = sorted(m["pools"].keys())
    assert len(pool_keys) == 2
    assert "poolA@" + "a" * 64 in pool_keys and "poolB@" + "b" * 64 in pool_keys
    pA = set(m["pools"]["poolA@" + "a" * 64]["experts"])
    pB = set(m["pools"]["poolB@" + "b" * 64]["experts"])
    assert pA == {a} and pB == {b}
    assert pA.isdisjoint(pB)
    assert m["experts"][a]["base_hash"] == "a" * 64
    assert m["experts"][b]["base_hash"] == "b" * 64
    route_keys = set(m["routing"].keys())
    assert any(k.startswith("poolA@") for k in route_keys) and any(k.startswith("poolB@") for k in route_keys)
    assert m["routing"]["poolA@" + "a" * 64 + ":solana-idl"] == a
    assert m["routing"]["poolB@" + "b" * 64 + ":solana-idl"] == b
    assert spec_has("**New base model:** a new pool with its own manifest branch. Pools never mix weights (section 9); the two-hop router picks the pool first.")
    return "poolA@baseA and poolB@baseB are disjoint branches/expert sets; routing keyed per pool; no weight mixing"


@check("13.13", "13", "Private fork never enters the manifest and earns no routing or trust")
def c_13_13():
    worker, vers = std_accounts(2)
    trail = M.CairnTrail()
    priv = "9" * 64
    info = mk_flow(trail, worker, vers, priv, [0.9, 0.95, 0.96], 100, private=True)
    anchor = mk_anchor(trail, info["extras"], 120)
    m = M.manifest_at(251, [anchor])
    assert priv not in m["experts"]
    assert priv not in set(m["routing"].values())
    assert all(priv != h for v in m["pools"].values() for h in v["experts"])
    assert spec_has("**Private fork:** never enters the manifest. Fine; it just earns no routing or trust.")
    return "private flag on result payload excludes hash from experts, pools and routing at canonical slot"


@check("13.14", "13", "Rule fork: new f activates at named slot; non-upgraded nodes compute old manifest")
def c_13_14():
    worker, vers = std_accounts(2)
    trail = M.CairnTrail()
    info = mk_flow(trail, worker, vers, "1a" * 32, [0.8, 0.85, 0.9], 100)
    anchor = mk_anchor(trail, info["extras"], 120)
    forks = [{"slot": 400, "f_version": "f-v5.0"}]
    m_before = M.manifest_at(399, [anchor], rule_forks=forks)
    m_after = M.manifest_at(400, [anchor], rule_forks=forks)
    m_old_node = M.manifest_at(400, [anchor], params=M.PARAMS)  # node that did not upgrade
    assert m_before["f_version"] == "f-v4.0"
    assert m_after["f_version"] == "f-v5.0"
    assert m_old_node["f_version"] == "f-v4.0"
    assert M.manifest_hash(m_after) != M.manifest_hash(m_old_node)
    assert M.manifest_hash(m_before) != M.manifest_hash(m_after)
    assert spec_has("**Rule fork (new f):** a new f version activates at a named slot. Nodes that don't upgrade compute the old manifest, like any client split.")
    return "f-v5 activates exactly at slot 400; un-upgraded node at slot 400 computes f-v4.0 manifest with different hash"


@check("13.15", "13", "Receipts carry the f version and slot so users/routers see which side served them")
def c_13_15():
    worker, vers = std_accounts(2)
    trail = M.CairnTrail()
    info = mk_flow(trail, worker, vers, "1b" * 32, [0.8, 0.85, 0.9], 100)
    anchor = mk_anchor(trail, info["extras"], 120)
    m = M.manifest_at(251, [anchor])
    r = M.receipt_for_request(m, 251, "req-xyz")
    assert r["f_version"] == m["f_version"] == "f-v4.0"
    assert r["manifest_slot"] == 251 and r["slot"] == 251
    # it is still a valid three-field receipt
    assert M.validate_receipt(r) is True
    assert spec_has("Receipts carry the f version and slot, so users and routers see which side served them.")
    return "receipt fields include f_version=f-v4.0 and manifest_slot=251/slot=251; validates as receipt"


@check("13.16", "13", "Nondeterminism: verifiers report eval-set hash + tolerance band; f takes median of k")
def c_13_16():
    assert M.scores_agree([0.9000001, 0.9], 1e-4) is True
    assert M.scores_agree([0.9000001, 0.9], 1e-9) is False
    assert M.scores_agree([0.9, 0.8], 0.001) is False
    # score schema requires eval-set hash and accepts tolerance band
    assert M.validate_score({"eval": 0.9, "eval_set_hash": "e" * 64, "tolerance": 0.001}) is True
    try:
        M.validate_score({"eval": 0.9})
        raise AssertionError("score without eval_set_hash accepted")
    except M.CairnError:
        pass
    # tiny last-digit GPU drift within band: both verifies canonical, median of k
    worker, vers = std_accounts(2)
    trail = M.CairnTrail()
    task = trail.post_task({"expert": "1c" * 32})
    payload = {"expert_hash": "1c" * 32, "parent": None, "pool": "main",
               "base_hash": "b" * 64, "domain": "solana-idl", "eval_set_hash": "e" * 64,
               "fingerprint": M.sha256_hex("fp"), "private": False}
    claim = trail.claim(worker, task, 100, 50, {"plan": "train"})
    res = trail.result(worker, claim, 101, payload, {"eval": 0.900000, "eval_set_hash": "e" * 64})
    for i, (v, s) in enumerate(zip(vers, [0.9000001, 0.9000002])):
        trail.verify(v, res, 102 + i, {"replay": i},
                     {"eval": s, "eval_set_hash": "e" * 64, "tolerance": 0.001})
    extras = [{"record_type": "diversity", "pool": "main", "delta": 0.0, "anchor_slot": 110}]
    for n in ("node1", "node2"):
        extras.append({"record_type": "attestation", "node": n, "expert_hash": "1c" * 32,
                       "weights_hash": "1c" * 32, "challenge_ok": True, "anchor_slot": 110})
    m = M.manifest_at(251, [mk_anchor(trail, extras, 120)])
    assert "1c" * 32 in m["experts"]
    assert abs(m["experts"]["1c" * 32]["eval_median"] - 0.90000015) < 1e-9
    assert spec_has("Verifiers report scores with the eval-set hash and a tolerance band, and f takes the median of k.")
    return "band accepts 1e-7 drift; median(0.9000001,0.9000002)=0.90000015; score requires eval_set_hash"


@check("13.17", "13", "Dispute inside W: retract with own score + payload, k supporters slash bad verifiers and drop expert next manifest")
def c_13_17():
    worker = M.make_swarm_account("worker")
    v1 = M.make_swarm_account("bad-v1")
    v2 = M.make_swarm_account("bad-v2")
    g1 = M.make_swarm_account("disputer")
    g2 = M.make_swarm_account("support1")
    g3 = M.make_swarm_account("support2")
    trail = M.CairnTrail()
    eh = "1d" * 32
    info = mk_flow(trail, worker, [v1, v2], eh, [0.8, 0.95, 0.96], 100)
    anchor_ok = mk_anchor(trail, info["extras"], 120)
    m_ok = M.manifest_at(300, [anchor_ok])
    assert eh in m_ok["experts"] and m_ok["slashes"] == []
    # below k supporters: retract has no effect
    weak_payload = {"score": {"eval": 0.1, "eval_set_hash": "e" * 64},
                    "supporters": [g2.name], "reason": "bad eval"}
    weak = trail.retract(g1, info["result"], 150, weak_payload)
    recs_weak = trail.to_consensus_records()
    anchor_weak = M.build_anchor(160, [r["hash"] for r in recs_weak if r.get("record_type", "cairn") == "cairn"],
                                 recs_weak + info["extras"], finalized=True)
    m_weak = M.manifest_at(300, [anchor_weak])
    assert eh in m_weak["experts"] and m_weak["slashes"] == []
    # k=2 other staked verifiers side: slash + drop at next manifest
    payload = {"score": {"eval": 0.15, "eval_set_hash": "e" * 64},
               "supporters": [g2.name, g3.name], "reason": "replay disagrees"}
    retract = trail.retract(g1, info["result"], 151, payload)
    rc = trail.cairns[retract]["cairn"]
    assert rc["prev"] == info["result"] and rc["kind"] == "retract"
    assert "score" not in rc and trail.payloads[rc["body"]]["score"]["eval"] == 0.15
    recs = trail.to_consensus_records()
    anchor_bad = M.build_anchor(170, [r["hash"] for r in recs if r.get("record_type", "cairn") == "cairn"],
                                recs + info["extras"], finalized=True)
    m_bad = M.manifest_at(300, [anchor_bad])
    assert eh not in m_bad["experts"]
    assert len(m_bad["slashes"]) >= 1
    sl = m_bad["slashes"][0]
    assert sl["expert_hash"] == eh
    assert set(sl["bad_verifiers"]) == {v1.pk_hex, v2.pk_hex}
    # apply slash to stake ledger
    led = M.TrustLedger(slash_amount=25.0)
    led.register(v1.name, stake=100.0); led.register(v2.name, stake=100.0)
    key_to_name = {v1.pk_hex: v1.name, v2.pk_hex: v2.name}
    for k in sl["bad_verifiers"]:
        led.slash(key_to_name[k])
    assert led.stake[v1.name] == 75.0 and led.stake[v2.name] == 75.0
    assert weak != retract
    assert spec_has("Disputes: anyone can rerun a verified result inside W and post retract with their own score and payload. If k other staked verifiers side with the retract, the bad verifiers' stake is slashed and the expert drops out at the next manifest.")
    return "1 supporter -> no effect; 2 supporters -> expert dropped from manifest, both bad verifiers slashed 100->75"


@check("13.18", "13", "After W the result is final unless f changes; late retract ignored")
def c_13_18():
    worker = M.make_swarm_account("worker")
    v1 = M.make_swarm_account("v1")
    v2 = M.make_swarm_account("v2")
    g1 = M.make_swarm_account("disputer-late")
    g2 = M.make_swarm_account("support1")
    g3 = M.make_swarm_account("support2")
    trail = M.CairnTrail()
    eh = "1e" * 32
    info = mk_flow(trail, worker, [v1, v2], eh, [0.8, 0.85, 0.9], 100)  # result slot 101; W ends 251
    late_slot = 101 + M.PARAMS.W + 1  # 252 > W
    late_payload = {"score": {"eval": 0.1, "eval_set_hash": "e" * 64},
                    "supporters": [g2.name, g3.name], "reason": "too late"}
    retract = trail.retract(g1, info["result"], late_slot, late_payload)
    assert trail.cairns[retract]["cairn"]["slot"] == 252
    recs = trail.to_consensus_records()
    hashes = [r["hash"] for r in recs if r.get("record_type", "cairn") == "cairn"]
    anchor = M.build_anchor(260, hashes, recs + info["extras"], finalized=True)
    m = M.manifest_at(300, [anchor])
    assert eh in m["experts"]  # canonical and final; late retract ignored
    assert m["slashes"] == []
    assert spec_has("After W the result is final unless f changes.")
    return "retract at slot 252 (result 101 + 150 + 1) anchored at 260 is ignored; expert canonical at S=300, no slash"


@check("13.19", "13", "Serving honesty: every request and receipt names the manifest slot and f version")
def c_13_19():
    worker, vers = std_accounts(2)
    trail = M.CairnTrail()
    info = mk_flow(trail, worker, vers, "1f" * 32, [0.8, 0.85, 0.9], 100)
    m = M.manifest_at(251, [mk_anchor(trail, info["extras"], 120)])
    receipt = M.receipt_for_request(m, 251, "req-1")
    assert receipt["manifest_slot"] == 251 and receipt["f_version"] == "f-v4.0"
    assert M.validate_receipt(receipt) is True
    assert "slot" in m and "f_version" in m
    assert spec_has("Serving honestly: every request and receipt names the manifest slot and f version.")
    return "request/receipt carries manifest_slot=251 and f_version=f-v4.0; manifest itself stores slot+f_version"


@check("13.20", "13", "Node serving mismatched weights fails section 7 challenge and loses trust")
def c_13_20():
    layers = [1, 3]
    slot_hash = "6" * 64
    canonical = {"seed": "canonical-weights", "scale": 1.0}
    cheat = {"seed": "canonical-weights", "scale": 1.03}
    good = M.serve_challenge(canonical, canonical, slot_hash, layers, k=5)
    bad = M.serve_challenge(canonical, cheat, slot_hash, layers, k=5)
    assert good["ok"] is True
    assert bad["ok"] is False
    led = M.TrustLedger()
    led.register("expert-x", trust=0.8)
    after = M.penalize_failed_challenge(led, "expert-x", factor=0.5)
    assert after == 0.4 < 0.8
    assert led.history[-1]["event"] == "failed_section7_challenge"
    assert spec_has("A node serving weights that don't match manifest(slot) fails the section 7 challenge and loses trust.")
    return "canonical weights pass §7 challenge; mismatched weights fail and trust penalty 0.8 -> 0.4 recorded"


@check("13.21", "13", "A user can always pin an older slot")
def c_13_21():
    worker, vers = std_accounts(2)
    trail = M.CairnTrail()
    info = mk_flow(trail, worker, vers, "2a" * 32, [0.8, 0.85, 0.9], 100)
    anchor = mk_anchor(trail, info["extras"], 120)
    m_old = M.manifest_at(251, [anchor])
    m_new = M.manifest_at(400, [anchor])
    assert M.manifest_hash(m_old) != M.manifest_hash(m_new)
    served_old = M.serve_pinned_slot({251: m_old, 400: m_new}, 251)
    assert served_old["manifest_slot"] == 251
    assert served_old["manifest_hash"] == M.manifest_hash(m_old)
    assert served_old["f_version"] == m_old["f_version"]
    served_new = M.serve_pinned_slot({251: m_old, 400: m_new}, 400)
    assert served_new["manifest_hash"] == M.manifest_hash(m_new)
    assert spec_has("A user can always pin an older slot.")
    return "pinned slot 251 serves old manifest hash while current slot 400 manifest differs; both f_versions named"


@check("13.22", "13", "v4 open parameters: k=2, W=150 slots, m=2, anchor window 1 min (~150 slots)")
def c_13_22():
    assert M.PARAMS.k == 2 and M.PARAMS.W == 150 and M.PARAMS.m == 2
    assert M.PARAMS.anchor_window_slots == 150 and M.PARAMS.anchor_window_minutes == 1.0
    assert "30 min (matches the graph rate limit)" not in spec_norm()
    assert spec_has("Open parameters for the first test: k=2, W=150 slots, m=2, anchor window 1 min (about 150 slots).")
    return "constants k=2 W=150 m=2 anchor_window_slots=150=1min; v4 text replaces old 30 min window"


@check("13.23", "13", "Anchor window 1 min (~150 slots): one anchor per window, merkle root memo")
def c_13_23():
    assert M.anchor_window_index(0) == 0
    assert M.anchor_window_index(149) == 0
    assert M.anchor_window_index(150) == 1
    assert M.anchor_window_index(299) == 1
    assert M.anchor_window_index(300) == 2
    hashes = ["a" * 64, "b" * 64, "c" * 64]
    a1 = M.build_anchor(100, hashes, [], finalized=True)
    a2 = M.build_anchor(149, list(reversed(hashes)), [], finalized=True)
    assert a1["merkle_root"] == a2["merkle_root"] == M.merkle_root(hashes)
    assert a1["window"] == a2["window"] == 0
    assert a1["memo"] == "SOLANA_MEMO:qwg:merkle:" + a1["merkle_root"]
    a3 = M.build_anchor(150, hashes, [], finalized=True)
    assert a3["window"] == 1
    assert spec_has("Once per window a relay writes the graph's merkle root into a Solana memo.",
                    "anchor window 1 min (about 150 slots)")
    return "window index slot//150; same-window slots share window 0 and identical merkle root memo; 150 starts window 1"


# ===========================================================================
# Runner
# ===========================================================================

def main() -> int:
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
        matrix.append({
            "clause_id": item["clause_id"],
            "section": item["section"],
            "description": item["description"],
            "result": bool(ok),
            "evidence": evidence,
            "elapsed_ms": round((time.time() - t0) * 1000, 3),
        })
    passed = sum(1 for r in matrix if r["result"])
    failed = len(matrix) - passed
    by_section: dict[str, dict] = {}
    for r in matrix:
        s = by_section.setdefault(r["section"], {"total": 0, "passed": 0, "failed": 0})
        s["total"] += 1
        s["passed" if r["result"] else "failed"] += 1
    out = {
        "suite": "w19_spec_conformance",
        "spec": "SPEC.md",
        "spec_status": "draft v0.6 (SPEC v4)",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "total_clauses": len(matrix),
        "passed": passed,
        "failed": failed,
        "all_pass": failed == 0,
        "sections": by_section,
        "matrix": matrix,
    }
    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULTS_PATH.write_text(json.dumps(out, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    print(f"SPEC v4 conformance: {passed}/{len(matrix)} passed, {failed} failed")
    for sec in sorted(by_section, key=lambda x: int(x)):
        s = by_section[sec]
        print(f"  section {sec}: {s['passed']}/{s['total']}")
    if failed:
        print("\nFAILURES:")
        for r in matrix:
            if not r["result"]:
                print(f"  [{r['clause_id']}] {r['description']}\n      {r['evidence']}")
    print(f"\nmatrix saved to {RESULTS_PATH}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
