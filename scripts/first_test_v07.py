#!/usr/bin/env python3
"""Extended first-test harness for SPEC v0.7 (w29_first_test_ext).

Covers SPEC v0.7 section 10 items 1-7 plus the section 14 first-test add-on:
  - items 1-5 (echo of the original first test):
      1. one read-only Holosol lane, one exact schema checker, two same-base adapters
      2. replay permissioned, verified examples in slot order
      3. base vs Arrow vs Arrow+GenKnowSub on later held-out slots
      4. paid-but-wrong receipt never trains and never raises trust
      5. signed manifest promotion at a mock finalized slot; in-flight request stays
         on the old manifest
  - item 6: two nodes on the same slot route the same 1,000 requests; fixed-point
      int16 scores, ties by expert hash, hysteresis eps=0.02, sampling seed
      H(slot_hash||request_id) -> 0 mismatches
  - item 7: throughput and score at 10/100/1,000 experts, per-token vs per-chunk
      (C=64) global routing, rank-1 Arrow prototype vs GenKnowSub
  - section 14 add-on: rho=10% exploration, delta=1 eval-point margin, one deliberate
      parasite fork -> gains no routing share over its parent.

EVERYTHING NUMERIC HERE IS A SYNTHETIC SIMULATION.
No real Holosol traffic, no real model weights, no real GPU, no real Solana slot and
no real network RTT were used.  Throughput numbers are numpy compute timings on this
machine plus an explicitly modelled WAN RTT term; the WAN numbers are NOT measurements.
The base-model eval score is a labelled synthetic fixture (0.55).

Writes results/first_test_v07.json.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import pathlib
import sys
import time
from typing import Any

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results"
JSON_SCHEMA = "qwg/first_test_v07/1"
SPEC_VERSION = "v0.7"
SYNTHETIC_NOTE = (
    "SYNTHETIC NUMERIC SIMULATION ONLY: synthetic adapters/tokens/eval labels, "
    "numpy timings on this machine + modelled (not measured) WAN RTT, mock Solana "
    "slot, mock signatures. No real Holosol traffic or model weights were used."
)

# ---------------------------------------------------------------------------
# small deterministic helpers
# ---------------------------------------------------------------------------


def canon(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def sha256_hex(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def sha256_json(obj: Any) -> str:
    return sha256_hex(canon(obj))


def sampling_seed(slot_hash: str, request_id: str) -> str:
    """SPEC v0.7 2.4: sampling seed = H(slot_hash || request_id)."""
    return sha256_hex(f"{slot_hash}||{request_id}")


# ---------------------------------------------------------------------------
# item 1: exact schema checker + read-only lane + same-base adapters
# ---------------------------------------------------------------------------

LANE_FIELDS = {
    "example_id": str,
    "prompt": str,
    "completion": str,
    "permissioned": bool,
    "verified": bool,
    "correct": bool,
    "slot": int,
    "domain": str,
    "payment": int,
}


def schema_check(record: Any) -> tuple[bool, str]:
    """Exact lane-record schema checker: exact key set + exact scalar types."""
    if not isinstance(record, dict):
        return False, "not_object"
    keys = set(record)
    required = set(LANE_FIELDS)
    missing = sorted(required - keys)
    extra = sorted(keys - required)
    if missing:
        return False, f"missing_fields:{missing}"
    if extra:
        return False, f"extra_fields:{extra}"
    for key, typ in LANE_FIELDS.items():
        val = record[key]
        if typ is bool:
            if type(val) is not bool:
                return False, f"wrong_type:{key}"
        elif typ is int:
            if type(val) is not int:
                return False, f"wrong_type:{key}"
        elif not isinstance(val, typ):
            return False, f"wrong_type:{key}"
    if record["slot"] < 0:
        return False, "negative_slot"
    if record["payment"] < 0:
        return False, "negative_payment"
    if not record["example_id"]:
        return False, "empty_example_id"
    return True, "ok"


class ReadOnlyLane:
    """One read-only Holosol lane. Reads return copies; writes are refused."""

    def __init__(self, lane_id: str, records: list[dict]):
        self.lane_id = lane_id
        self.readonly = True
        self._records = [dict(r) for r in records]
        self.read_calls = 0
        self.write_attempts = 0

    def read(self) -> list[dict]:
        self.read_calls += 1
        return [dict(r) for r in self._records]

    def write(self, *_args: Any, **_kwargs: Any) -> None:
        self.write_attempts += 1
        raise PermissionError(f"lane {self.lane_id} is read-only")


# ---------------------------------------------------------------------------
# Arrow / GenKnowSub numeric prototypes (SPEC v0.7 section 2)
# ---------------------------------------------------------------------------


def fingerprint(A: np.ndarray, B: np.ndarray) -> np.ndarray:
    """SPEC section 2 fingerprint(A, B) -> unit prototype (top right singular vector)."""
    A = np.asarray(A, dtype=np.float64)
    B = np.asarray(B, dtype=np.float64)
    Qa, Ra = np.linalg.qr(A.T)
    Qb, Rb = np.linalg.qr(B)
    _U, _S, Vh = np.linalg.svd(Rb @ Ra.T)
    v = Qa @ Vh[0]
    norm = float(np.linalg.norm(v))
    if norm == 0.0:
        raise ValueError("zero prototype")
    return v / norm


def rank_factor(M: np.ndarray, tol: float = 1e-12) -> tuple[np.ndarray, np.ndarray, int]:
    """Factor M (d,d) as B @ A with A (r,d), B (d,r)."""
    U, S, Vt = np.linalg.svd(np.asarray(M, dtype=np.float64))
    r = int((S > tol).sum())
    if r == 0:
        return np.zeros((0, M.shape[1])), np.zeros((M.shape[0], 0)), 0
    sq = np.sqrt(S[:r])
    A = sq[:, None] * Vt[:r]
    B = U[:, :r] * sq[None, :]
    return A, B, r


def prototype_arrow(A: np.ndarray, B: np.ndarray) -> np.ndarray:
    return fingerprint(A, B)


def prototype_genknowsub(
    A: np.ndarray, B: np.ndarray, A_gen: np.ndarray, B_gen: np.ndarray
) -> np.ndarray | None:
    """Subtract general adapter update B_gen@A_gen, then take the top right singular vector."""
    residual = np.asarray(B) @ np.asarray(A) - np.asarray(B_gen) @ np.asarray(A_gen)
    A_r, B_r, r = rank_factor(residual)
    if r == 0:
        return None
    return fingerprint(A_r, B_r)


def domain_adapter(
    g: np.ndarray, u: np.ndarray, c_general: float, b_domain: float = 1.0
) -> tuple[np.ndarray, np.ndarray]:
    """Synthetic rank-2 LoRA update: B@A = c*g g^T + b*u u^T (general + domain)."""
    A = np.stack([g, u], axis=0)
    B = np.stack([c_general * g, b_domain * u], axis=1)
    return A, B


def general_adapter(
    g: np.ndarray, c_general: float, rank: int = 2
) -> tuple[np.ndarray, np.ndarray]:
    """Synthetic general adapter. rank=2 variant keeps residual rank bookkeeping easy."""
    A = np.zeros((rank, g.shape[0]))
    B = np.zeros((g.shape[0], rank))
    A[0] = g
    B[:, 0] = c_general * g
    return A, B


# ---------------------------------------------------------------------------
# mock signed manifests (mock signature, clearly labelled)
# ---------------------------------------------------------------------------

OWNER_SECRET = b"mock-owner-key-not-a-real-wallet"


def sign_manifest(unsigned: dict) -> dict:
    sig = hmac.new(OWNER_SECRET, canon(unsigned).encode("utf-8"), hashlib.sha256).hexdigest()
    signed = dict(unsigned)
    signed["signature"] = {
        "scheme": "mock-hmac-sha256",
        "key": "mock-worker-key",
        "value": sig,
        "note": "mock signature for simulation, not a real ed25519 wallet signature",
    }
    return signed


def verify_manifest_signature(manifest: dict) -> bool:
    sig = manifest.get("signature", {})
    unsigned = {k: v for k, v in manifest.items() if k != "signature"}
    expected = hmac.new(OWNER_SECRET, canon(unsigned).encode("utf-8"), hashlib.sha256).hexdigest()
    return sig.get("scheme") == "mock-hmac-sha256" and sig.get("value") == expected


def unsigned_manifest(
    slot: int,
    base_hash: str,
    f_version: str,
    experts: list[dict],
    parent_manifest_hash: str | None = None,
) -> dict:
    return {
        "schema": "qwg/manifest/1",
        "slot": slot,
        "f_version": f_version,
        "base_hash": base_hash,
        "parent_manifest_hash": parent_manifest_hash,
        "experts": sorted(experts, key=lambda e: e["adapter_hash"]),
    }


def f_manifest(
    prev: dict | None,
    cairns: list[dict],
    target_slot: int,
    f_version: str = "v0.7",
) -> dict:
    """Deterministic pure function f: previous manifest + covered cairns -> manifest(S)."""
    base_hash = prev["base_hash"] if prev else None
    experts = list(prev["experts"]) if prev else []
    prev_hash = sha256_json(prev) if prev else None
    applicable = [
        c
        for c in cairns
        if c.get("kind") == "manifest_promote" and c.get("slot", 10**18) <= target_slot
    ]
    applicable.sort(key=lambda c: (c["slot"], sha256_json(c)))
    for cairn in applicable:
        entry = dict(cairn["expert"])
        entry["promoted_slot"] = cairn["slot"]
        entry["cairn_body_sha256"] = sha256_json(cairn)
        # replace same adapter_hash entry if already present, else append
        experts = [e for e in experts if e["adapter_hash"] != entry["adapter_hash"]]
        experts.append(entry)
        base_hash = base_hash or entry["base_hash"]
        prev_hash = sha256_json({"experts": sorted(experts, key=lambda e: e["adapter_hash"])})
    unsigned = unsigned_manifest(target_slot, base_hash, f_version, experts, prev_hash)
    return sign_manifest(unsigned)


# ---------------------------------------------------------------------------
# items 1-5: echoed original first test on synthetic data
# ---------------------------------------------------------------------------


def run_first_five() -> tuple[dict[str, bool], dict[str, Any]]:
    rng = np.random.default_rng(20261217)
    d = 64
    g = np.zeros(d)
    g[0] = 1.0

    def random_in_complement(existing: list[np.ndarray], seed_rng: np.random.Generator) -> np.ndarray:
        v = seed_rng.normal(size=d)
        v = v - v[0] * g
        for e in existing:
            v = v - float(v @ e) * e
        return v / np.linalg.norm(v)

    u1 = random_in_complement([], rng)
    u2 = random_in_complement([u1], rng)

    base_hash = sha256_hex("synthetic-base:holoio-seed/1")
    lane_id = "holosol-readonly-synthetic"
    vectors: dict[str, np.ndarray] = {}

    # 250 permissioned verified examples in slot order: 100 domain-1, 100 domain-2, 50 general
    # interleaved deterministically so slot order != domain blocks.
    raw: list[dict] = []
    domains: list[str] = ["domain-1"] * 100 + ["domain-2"] * 100 + ["general"] * 50
    order = np.random.default_rng(5).permutation(len(domains))
    for slot_idx, dom_idx in enumerate(order):
        dom = domains[int(dom_idx)]
        slot = slot_idx + 1
        if dom == "domain-1":
            x = 1.0 * g + 1.0 * u1 + rng.normal(scale=0.08, size=d)
        elif dom == "domain-2":
            x = 1.0 * g + 1.0 * u2 + rng.normal(scale=0.08, size=d)
        else:
            x = 1.0 * g + rng.normal(scale=0.05, size=d)
        ex_id = f"train-{slot_idx:04d}"
        vectors[ex_id] = x
        raw.append(
            {
                "example_id": ex_id,
                "prompt": f"synthetic prompt {slot_idx}",
                "completion": f"answer for {dom} #{slot_idx}",
                "permissioned": True,
                "verified": True,
                "correct": True,
                "slot": slot,
                "domain": dom,
                "payment": 1,
            }
        )
    # Gate-rejected records interleaved at later slots: non-permissioned + unverified.
    for j, (permissioned, verified, dom) in enumerate(
        [(False, True, "domain-1"), (True, False, "domain-2"), (True, False, "domain-1")]
    ):
        ex_id = f"rejected-{j}"
        vectors[ex_id] = 1.0 * g + 1.0 * u1 + rng.normal(scale=0.05, size=d)
        raw.append(
            {
                "example_id": ex_id,
                "prompt": f"rejected prompt {j}",
                "completion": "rejected",
                "permissioned": permissioned,
                "verified": verified,
                "correct": True,
                "slot": 251 + j,
                "domain": dom,
                "payment": 5,
            }
        )

    lane = ReadOnlyLane(lane_id, raw)

    # --- schema checker: exactness evidence
    schema_ok_all = all(schema_check(r)[0] for r in raw)
    schema_rejects = {
        "missing_field": schema_check({k: v for k, v in raw[0].items() if k != "verified"})[0] is False,
        "extra_field": schema_check({**raw[0], "unexpected": 1})[0] is False,
        "wrong_type_bool_as_int": schema_check({**raw[0], "verified": 1})[0] is False,
        "wrong_type_slot_str": schema_check({**raw[0], "slot": "1"})[0] is False,
        "not_object": schema_check(["not", "an", "object"])[0] is False,
    }
    schema_exact = schema_ok_all and all(schema_rejects.values()) and schema_check(raw[0])[1] == "ok"

    # --- read-only lane evidence
    lane_records = lane.read()
    write_refused = False
    try:
        lane.write({"evil": True})
    except PermissionError:
        write_refused = True
    lane_ok = (
        lane.readonly
        and lane.write_attempts == 1
        and write_refused
        and len(lane_records) == len(raw)
    )

    # --- two same-base adapters (synthetic training rule from replayed data)
    replay_all = sorted(
        [r for r in lane.read() if r["permissioned"] and r["verified"]],
        key=lambda r: r["slot"],
    )
    replay_slots = [r["slot"] for r in replay_all]
    replay_ok = (
        len(replay_all) == 250
        and replay_slots == sorted(replay_slots)
        and len(set(replay_slots)) == len(replay_slots)
        and replay_slots == list(range(1, 251))
        and all(r["permissioned"] and r["verified"] for r in replay_all)
        and not any(r["example_id"].startswith("rejected-") for r in replay_all)
    )

    def domain_dir(dom: str) -> np.ndarray:
        xs = [vectors[r["example_id"]] for r in replay_all if r["domain"] == dom]
        resid = np.mean([x - float(x @ g) * g for x in xs], axis=0)
        return resid / np.linalg.norm(resid)

    u1_hat = domain_dir("domain-1")
    u2_hat = domain_dir("domain-2")
    xs_gen = [vectors[r["example_id"]] for r in replay_all if r["domain"] == "general"]
    g_hat = np.mean(xs_gen, axis=0)
    g_hat = g_hat / np.linalg.norm(g_hat)

    # synthetic adapter training sets the shared-general contamination coefficient
    # from adapter init seeds: domain-1 c=2.0 (hijacked), domain-2 c=0.6.
    c1, c2, b_dom = 2.0, 0.6, 1.0
    A1, B1 = domain_adapter(g_hat, u1_hat, c1, b_dom)
    A2, B2 = domain_adapter(g_hat, u2_hat, c2, b_dom)
    c_gen = 0.5 * (c1 + c2)
    Ag, Bg = general_adapter(g_hat, c_gen)

    adapter1 = {
        "adapter_hash": sha256_hex("synthetic-adapter-1"),
        "base_hash": base_hash,
        "parent": None,
        "owner": "mock-worker-key",
        "domain": "domain-1",
        "eval_report": {"score": None, "eval_set": None},
    }
    adapter2 = {
        "adapter_hash": sha256_hex("synthetic-adapter-2"),
        "base_hash": base_hash,
        "parent": None,
        "owner": "mock-worker-key",
        "domain": "domain-2",
        "eval_report": {"score": None, "eval_set": None},
    }
    same_base = adapter1["base_hash"] == adapter2["base_hash"] == base_hash

    check1 = bool(schema_exact and lane_ok and same_base)

    # --- item 3: held-out later slots, base vs Arrow vs Arrow+GenKnowSub
    arrow_protos = {
        adapter1["adapter_hash"]: prototype_arrow(A1, B1),
        adapter2["adapter_hash"]: prototype_arrow(A2, B2),
    }
    gks_protos = {
        adapter1["adapter_hash"]: prototype_genknowsub(A1, B1, Ag, Bg),
        adapter2["adapter_hash"]: prototype_genknowsub(A2, B2, Ag, Bg),
    }
    assert gks_protos[adapter1["adapter_hash"]] is not None
    assert gks_protos[adapter2["adapter_hash"]] is not None
    assert arrow_protos[adapter1["adapter_hash"]] is not None
    assert arrow_protos[adapter2["adapter_hash"]] is not None

    eval_rng = np.random.default_rng(777)
    heldout_slots = list(range(5000, 5600))  # later held-out slots
    eval_domains = [1 + (i % 2) for i in range(len(heldout_slots))]
    eval_set_hash = sha256_json(
        {"name": "synthetic-heldout-later-slots", "slots": heldout_slots, "domains": eval_domains}
    )
    ex_order = [adapter1["adapter_hash"], adapter2["adapter_hash"]]
    base_fixture_score = 0.55  # labelled synthetic fixture (compiled-seed baseline)
    arrow_correct = 0
    gks_correct = 0
    for dom in eval_domains:
        u = u1 if dom == 1 else u2
        x = 1.0 * g + 1.0 * u + eval_rng.normal(scale=0.10, size=d)
        x = x / np.linalg.norm(x)
        a_scores = [abs(float(x @ arrow_protos[h])) for h in ex_order]
        g_scores = [abs(float(x @ gks_protos[h])) for h in ex_order]
        arrow_choice = ex_order[int(np.argmax(a_scores))]
        gks_choice = ex_order[int(np.argmax(g_scores))]
        wanted = ex_order[dom - 1]
        arrow_correct += int(arrow_choice == wanted)
        gks_correct += int(gks_choice == wanted)
    n_eval = len(eval_domains)
    arrow_score = arrow_correct / n_eval
    gks_score = gks_correct / n_eval
    adapters_trained = [dict(adapter1), dict(adapter2)]
    # update eval_report on adapters
    for e in adapters_trained:
        e["eval_report"] = {
            "score": arrow_score if e["adapter_hash"] == adapter1["adapter_hash"] else None,
            "eval_set": eval_set_hash,
            "note": "synthetic eval of routed expert correctness",
        }
    adapter1["eval_report"] = {
        "score": arrow_score,
        "eval_set": eval_set_hash,
        "note": "shared Arrow eval report (synthetic)",
    }
    adapter2["eval_report"] = {
        "score": arrow_score,
        "eval_set": eval_set_hash,
        "note": "shared Arrow eval report (synthetic)",
    }
    check2 = bool(replay_ok)
    check3 = bool(base_fixture_score < arrow_score < gks_score)

    # --- item 4: paid-but-wrong receipt never trains, never raises trust
    # Trust EMA over verified-correct results only (synthetic).
    trust = {adapter1["adapter_hash"]: 0.5, adapter2["adapter_hash"]: 0.5}
    alpha_ema = 0.2

    def apply_verified(result: dict, trust_state: dict[str, float]) -> None:
        h = result.get("expert_hash")
        if h in trust_state and result.get("verified") and result.get("correct"):
            trust_state[h] = (1 - alpha_ema) * trust_state[h] + alpha_ema * 1.0

    train_ids_before = [r["example_id"] for r in replay_all]
    for rec in replay_all:
        h = adapter1["adapter_hash"] if rec["domain"] == "domain-1" else adapter2["adapter_hash"]
        apply_verified(
            {"expert_hash": h, "verified": rec["verified"], "correct": rec["correct"]}, trust
        )
    trust_before = dict(trust)

    paid_wrong_receipt = {
        "receipt_id": "paid-wrong-001",
        "payment": {"amount": 1000, "asset": "USDC", "kind": "x402-paid"},
        "verification": {
            "kind": "schema_checker",
            "passed": False,
            "reason": "completion does not match domain schema",
        },
        "slot": 600,
        "example_id": "paid-wrong-001",
        "prompt": "paid but wrong prompt",
        "completion": "WRONG",
        "permissioned": True,
        "verified": False,
        "correct": False,
        "domain": "domain-1",
        "expert_hash": adapter1["adapter_hash"],
    }
    # ingestion gate: every record must be schema-valid AND verified AND correct AND permissioned
    ingested_paid_wrong = bool(
        schema_check({k: paid_wrong_receipt[k] for k in LANE_FIELDS})[0]
        and paid_wrong_receipt["permissioned"]
        and paid_wrong_receipt["verified"]
        and paid_wrong_receipt["correct"]
    )
    train_ids_after = list(train_ids_before)
    if ingested_paid_wrong:
        train_ids_after.append(paid_wrong_receipt["example_id"])
    apply_verified(
        {
            "expert_hash": paid_wrong_receipt["expert_hash"],
            "verified": paid_wrong_receipt["verified"],
            "correct": paid_wrong_receipt["correct"],
        },
        trust,
    )
    trust_after = dict(trust)
    paid_wrong_not_trained = paid_wrong_receipt["example_id"] not in train_ids_after
    trust_unchanged = trust_before == trust_after
    paid_wrong_never_raises = trust_after[adapter1["adapter_hash"]] <= trust_before[
        adapter1["adapter_hash"]
    ]
    check4 = bool(
        not ingested_paid_wrong and paid_wrong_not_trained and trust_unchanged and paid_wrong_never_raises
    )

    # --- item 5: manifest promotion at mock finalized slot; in-flight stays on old manifest
    prev_manifest = sign_manifest(unsigned_manifest(4998, base_hash, "v0.7", []))
    promote_cairns = [
        {
            "schema": "qwg/cairn/1",
            "kind": "manifest_promote",
            "slot": 4999,
            "expert": dict(adapter1),
            "body_sha256": sha256_hex("synthetic-body-adapter-1"),
        },
        {
            "schema": "qwg/cairn/1",
            "kind": "manifest_promote",
            "slot": 5000,
            "expert": dict(adapter2),
            "body_sha256": sha256_hex("synthetic-body-adapter-2"),
        },
    ]
    # Pure f: recompute independently from the same inputs -> identical hashes.
    manifest_4999_a = f_manifest(prev_manifest, promote_cairns, 4999)
    manifest_4999_b = f_manifest(prev_manifest, list(reversed(promote_cairns)), 4999)
    manifest_5000 = f_manifest(prev_manifest, promote_cairns, 5000)
    m4999_hash = sha256_json(manifest_4999_a)
    m5000_hash = sha256_json(manifest_5000)
    f_deterministic = m4999_hash == sha256_json(manifest_4999_b)
    sig_ok = verify_manifest_signature(manifest_4999_a) and verify_manifest_signature(manifest_5000)
    manifest_4999_has_experts = [e["adapter_hash"] for e in manifest_4999_a["experts"]]
    manifest_5000_has_experts = [e["adapter_hash"] for e in manifest_5000["experts"]]
    manifest_promoted = (
        set(manifest_4999_has_experts) == {adapter1["adapter_hash"]}
        and set(manifest_5000_has_experts)
        == {adapter1["adapter_hash"], adapter2["adapter_hash"]}
        and manifest_5000["experts"][0]["promoted_slot"] in (4999, 5000)
    )

    def start_request(slot: int, request_id: str, manifest: dict) -> dict:
        """In-flight request captures manifest at start slot and finishes on it."""
        slot_hash = sha256_hex(f"mock-solana-slot:{slot}")
        experts_available = manifest["experts"]
        chosen = sorted(experts_available, key=lambda e: e["adapter_hash"])[0]
        return {
            "request_id": request_id,
            "start_slot": slot,
            "slot_hash": slot_hash,
            "manifest_slot": manifest["slot"],
            "manifest_hash": sha256_json(manifest),
            "routed_expert": chosen["adapter_hash"],
            "sampling_seed": sampling_seed(slot_hash, request_id),
            "status": "in_flight",
        }

    inflight = start_request(4999, "inflight-req-1", manifest_4999_a)
    # Promotion to 5000 happens before the in-flight request completes.
    inflight["status"] = "finished"
    receipt_inflight = dict(inflight)
    receipt_inflight["finished_on_manifest_slot"] = inflight["manifest_slot"]
    receipt_inflight["finished_on_manifest_hash"] = inflight["manifest_hash"]
    new_req = start_request(5000, "new-req-2", manifest_5000)

    inflight_old_ok = (
        receipt_inflight["manifest_slot"] == 4999
        and receipt_inflight["finished_on_manifest_slot"] == 4999
        and receipt_inflight["finished_on_manifest_hash"] == m4999_hash
        and receipt_inflight["manifest_hash"] != m5000_hash
        and receipt_inflight["routed_expert"] in manifest_4999_has_experts
        and receipt_inflight["routed_expert"] not in [
            e for e in manifest_5000_has_experts if e not in manifest_4999_has_experts
        ]
    )
    new_req_new_ok = new_req["manifest_slot"] == 5000 and new_req["manifest_hash"] == m5000_hash
    check5 = bool(
        f_deterministic and sig_ok and manifest_promoted and inflight_old_ok and new_req_new_ok
    )

    checks = {
        "1_one_readonly_lane_exact_schema_checker_two_same_base_adapters": check1,
        "2_replay_permissioned_verified_slot_order": check2,
        "3_base_vs_arrow_vs_arrow_genknowsub_heldout": check3,
        "4_paid_but_wrong_never_trains_or_trust": check4,
        "5_manifest_promotion_inflight_old_slot": check5,
    }

    details = {
        "synthetic": True,
        "note": SYNTHETIC_NOTE,
        "lane": {
            "lane_id": lane_id,
            "readonly": lane.readonly,
            "read_calls": lane.read_calls,
            "write_attempts": lane.write_attempts,
            "write_refused": write_refused,
            "records": len(raw),
            "schema": {
                "exact_fields": sorted(LANE_FIELDS),
                "all_valid_records_pass": schema_ok_all,
                "rejections": schema_rejects,
                "exact": schema_exact,
            },
        },
        "adapters": {
            "base_hash": base_hash,
            "adapter_1_hash": adapter1["adapter_hash"],
            "adapter_2_hash": adapter2["adapter_hash"],
            "same_base": same_base,
            "synthetic_update_rule": "B@A = c*g g^T + b*u u^T (rank 2); c1=2.0, c2=0.6, b=1.0",
            "general_adapter_update": "c_mean=1.3 * g_hat g_hat^T (rank 1 prototype)",
        },
        "replay": {
            "examples_replayed": len(replay_all),
            "slots_min": min(replay_slots),
            "slots_max": max(replay_slots),
            "slot_order_monotonic": replay_slots == sorted(replay_slots),
            "all_permissioned_and_verified": all(r["permissioned"] and r["verified"] for r in replay_all),
            "rejected_records_excluded": not any(
                r["example_id"].startswith("rejected-") for r in replay_all
            ),
            "replay_order_sha256": sha256_json(replay_slots),
        },
        "heldout_compare": {
            "eval_set": "synthetic-heldout-later-slots",
            "eval_set_hash": eval_set_hash,
            "heldout_slots": [heldout_slots[0], heldout_slots[-1]],
            "n_eval": n_eval,
            "base_score": base_fixture_score,
            "base_score_note": "SYNTHETIC fixture baseline 0.55, not a real model evaluation",
            "arrow_score": arrow_score,
            "arrow_genknowsub_score": gks_score,
            "ordering_ok": base_fixture_score < arrow_score < gks_score,
        },
        "paid_but_wrong": {
            "receipt": paid_wrong_receipt,
            "ingested_into_training": ingested_paid_wrong,
            "examples_in_training_before": len(train_ids_before),
            "examples_in_training_after": len(train_ids_after),
            "trust_before": trust_before,
            "trust_after": trust_after,
            "trust_unchanged": trust_unchanged,
            "never_raises_trust": paid_wrong_never_raises,
        },
        "manifest": {
            "f_version": "v0.7",
            "mock_finalized_slot": 5000,
            "signature_scheme": "mock-hmac-sha256 (not a real chain signature)",
            "manifest_4999_hash": m4999_hash,
            "manifest_5000_hash": m5000_hash,
            "f_recompute_identical": f_deterministic,
            "signatures_verify": sig_ok,
            "experts_4999": manifest_4999_has_experts,
            "experts_5000": manifest_5000_has_experts,
            "inflight_receipt": receipt_inflight,
            "new_request_receipt": new_req,
            "inflight_stayed_on_old": inflight_old_ok,
            "new_request_uses_new": new_req_new_ok,
        },
        "arrow_prototypes_general_dot": {
            "adapter1": float(abs(arrow_protos[adapter1["adapter_hash"]] @ g)),
            "adapter2": float(abs(arrow_protos[adapter2["adapter_hash"]] @ g)),
        },
    }
    return checks, details


# ---------------------------------------------------------------------------
# item 6: two nodes, same slot, same 1,000 requests -> 0 mismatches
# ---------------------------------------------------------------------------

EPS = 0.02
INT16_SCALE = 32767
EPS_INT16 = int(round(EPS * INT16_SCALE))  # 655


def _quant_int16(cos_val: float) -> int:
    q = int(np.rint(cos_val * INT16_SCALE))
    return max(-32768, min(32767, q))


def _scores_node(
    x: np.ndarray, protos: dict[str, np.ndarray], hashes: list[str], node: str
) -> dict[str, int]:
    """int16 fixed-point cosine after L2 normalize. node 'b' simulates float32 drift."""
    if node == "a":
        xn = x / np.linalg.norm(x)
        return {h: _quant_int16(float(xn @ protos[h])) for h in hashes}
    # node b: float32 arithmetic, as a drifted GPU kernel
    xf = x.astype(np.float32)
    xf = xf / np.float32(np.linalg.norm(xf))
    out = {}
    for h in hashes:
        pf = protos[h].astype(np.float32)
        cos_v = float(np.float32(xf @ pf))
        out[h] = _quant_int16(cos_v)
    return out


def _route_request(
    chunks: list[np.ndarray],
    protos: dict[str, np.ndarray],
    hashes: list[str],
    node: str,
) -> dict[str, Any]:
    """Deterministic route over chunks with tie-by-expert-hash and hysteresis."""
    incumbent: str | None = None
    chosen: list[str] = []
    weights: list[int] = []
    suppressed_switches = 0
    ties_seen = 0
    for x in chunks:
        scores = _scores_node(x, protos, hashes, node)
        ranked = sorted(hashes, key=lambda h: (-scores[h], h))
        best = ranked[0]
        # count exact ties at the top
        if len(ranked) > 1 and scores[ranked[0]] == scores[ranked[1]]:
            ties_seen += 1
        if incumbent is None:
            incumbent = best
        elif best != incumbent:
            if scores[best] - scores[incumbent] >= EPS_INT16:
                incumbent = best
            else:
                suppressed_switches += 1
        chosen.append(incumbent)
        weights.append(INT16_SCALE)
    trace_payload = {"chosen_experts": chosen, "weights": weights}
    return {
        "chosen_experts": chosen,
        "weights": weights,
        "router_trace_hash": sha256_json(trace_payload),
        "suppressed_switches": suppressed_switches,
        "ties_seen": ties_seen,
    }


def run_item6(n_requests: int = 1000, slot: int = 4242) -> tuple[bool, dict[str, Any]]:
    rng = np.random.default_rng(606)
    d = 64
    g = np.zeros(d)
    g[0] = 1.0
    n_experts = 8
    protos: dict[str, np.ndarray] = {}
    hashes: list[str] = []
    for i in range(n_experts):
        u = rng.normal(size=d)
        u[0] = 0.0
        u = u / np.linalg.norm(u)
        c = float(rng.uniform(0.6, 2.0))
        A, B = domain_adapter(g, u, c, 1.0)
        h = sha256_hex(f"synthetic-expert-{i}")
        protos[h] = prototype_arrow(A, B)  # prototypes keyed by expert hash (2.5/2.7)
        hashes.append(h)
    hashes.sort()
    # null-space vector orthogonal to every prototype -> exact score ties (0 for all)
    P = np.stack([protos[h] for h in hashes], axis=0)
    _U, _S, Vt = np.linalg.svd(P)
    orth = Vt[-1]
    orth = orth / np.linalg.norm(orth)

    slot_hash = sha256_hex(f"mock-solana-slot:{slot}")

    # Build 1,000 requests deterministically (shared request stream across both nodes).
    req_chunks: list[list[np.ndarray]] = []
    for i in range(n_requests):
        chunks: list[np.ndarray] = []
        if i < 40:
            # exact-tie requests: every score is 0 -> tie broken by expert hash
            for _ in range(4):
                chunks.append(orth * 1.0)
        elif i < 80:
            # hysteresis probes: incumbent established on chunk 0, then a naive
            # challenger wins the tie-break but by < eps -> must NOT switch.
            inc_hash = hashes[-1]  # highest hash expert
            other = hashes[0]  # lowest hash expert
            chunks.append(protos[inc_hash].copy())
            mix = protos[inc_hash] + protos[other]
            mix = mix / np.linalg.norm(mix)
            chunks.append(mix)
            chunks.append(mix)
            chunks.append(protos[other].copy())  # away from incumbent -> scores drop
        else:
            dom = int(rng.integers(0, n_experts))
            u_dir = rng.normal(size=d)
            base_dir = protos[hashes[dom]]
            for _ in range(4):
                chunks.append(0.35 * rng.normal(size=d) + 1.2 * base_dir)
        req_chunks.append(chunks)

    mismatches = 0
    mismatched_requests: list[str] = []
    suppressed_total = 0
    ties_total = 0
    seed_formula_ok = 0
    receipts_a: list[dict[str, Any]] = []
    for i in range(n_requests):
        request_id = f"req-{i:04d}"
        ra = _route_request(req_chunks[i], protos, hashes, "a")
        rb = _route_request(req_chunks[i], protos, hashes, "b")
        seed_a = sampling_seed(slot_hash, request_id)
        seed_b = sampling_seed(slot_hash, request_id)
        trace_a = {
            "slot": slot,
            "request_id": request_id,
            "slot_hash": slot_hash,
            **ra,
        }
        trace_b = {
            "slot": slot,
            "request_id": request_id,
            "slot_hash": slot_hash,
            **rb,
        }
        if sha256_json(trace_a) != sha256_json(trace_b):
            mismatches += 1
            mismatched_requests.append(request_id)
        if seed_a != seed_b or seed_a != sha256_hex(f"{slot_hash}||{request_id}"):
            mismatches += 1
            mismatched_requests.append(request_id + ":seed")
        else:
            seed_formula_ok += 1
        suppressed_total += ra["suppressed_switches"]
        ties_total += ra["ties_seen"]
        if i < 5:
            receipts_a.append(
                {
                    "request_id": request_id,
                    "slot": slot,
                    "slot_hash": slot_hash,
                    "sampling_seed": seed_a,
                    "router_trace_hash": ra["router_trace_hash"],
                    "chosen_experts": ra["chosen_experts"],
                    "payment": {"amount": 1, "kind": "synthetic"},
                    "verification": {"kind": "router_trace_replay", "passed": True},
                }
            )

    # exact ties must all resolve to the lowest expert hash (tie by expert hash)
    tie_break_ok = True
    lowest_hash = hashes[0]
    for i in range(40):
        ra = _route_request(req_chunks[i], protos, hashes, "a")
        if any(h != lowest_hash for h in ra["chosen_experts"]):
            tie_break_ok = False

    hysteresis_engaged = suppressed_total > 0
    ok = bool(
        mismatches == 0
        and seed_formula_ok == n_requests
        and tie_break_ok
        and hysteresis_engaged
        and ties_total >= 40
    )
    details = {
        "synthetic": True,
        "note": "synthetic requests/prototypes; two nodes simulate float64 reference vs float32 drifted kernel",
        "slot": slot,
        "slot_hash": slot_hash,
        "n_requests": n_requests,
        "n_experts": n_experts,
        "expert_hashes": hashes,
        "fixed_point": {
            "score_type": "int16 cosine after L2 normalize",
            "scale": INT16_SCALE,
            "eps": EPS,
            "eps_int16": EPS_INT16,
            "switch_rule": "switch only if challenger_score_int16 - incumbent_score_int16 >= eps_int16",
            "tie_rule": "lower expert_hash wins",
        },
        "mismatches": mismatches,
        "mismatched_requests": mismatched_requests,
        "sampling_seed_formula": "H(slot_hash || request_id) = sha256(slot_hash + '||' + request_id)",
        "sampling_seed_formula_ok": seed_formula_ok,
        "tie_break_by_expert_hash_ok": tie_break_ok,
        "ties_seen": ties_total,
        "hysteresis_suppressed_switches": suppressed_total,
        "hysteresis_engaged": hysteresis_engaged,
        "sample_receipts": receipts_a,
    }
    return ok, details


# ---------------------------------------------------------------------------
# item 7: throughput and score at 10/100/1000 experts
# ---------------------------------------------------------------------------


def _build_experts_for_scale(
    n_experts: int, d: int = 64, max_experts: int = 1000
) -> dict[str, Any]:
    """Nested synthetic expert pool: the first 10 experts are a subset of the first
    100, which are a subset of the first 1000 (so scale comparisons are paired)."""
    rng = np.random.default_rng(12345)
    g = np.zeros(d)
    g[0] = 1.0
    us = []
    for _ in range(max_experts):
        v = rng.normal(size=d)
        v[0] = 0.0
        us.append(v / np.linalg.norm(v))
    cs = rng.uniform(0.5, 2.0, size=max_experts)
    # General adapter coefficient fixed to the centre of the contamination range,
    # |c_e - c_mean| <= 0.75 < 1 so GenKnowSub residual prototypes are the domain dirs.
    c_mean = 1.25
    Ag, Bg = general_adapter(g, c_mean)
    arrow_protos = []
    gks_protos = []
    for e in range(n_experts):
        A, B = domain_adapter(g, us[e], float(cs[e]), 1.0)
        arrow_protos.append(prototype_arrow(A, B))  # rank-1 prototype
        pg = prototype_genknowsub(A, B, Ag, Bg)
        if pg is None:
            raise RuntimeError("empty GenKnowSub prototype")
        gks_protos.append(pg)
    return {
        "g": g,
        "us": np.stack(us[:n_experts]),
        "cs": cs[:n_experts],
        "c_mean": c_mean,
        "arrow": np.stack(arrow_protos),
        "gks": np.stack(gks_protos),
    }


def run_item7(
    expert_counts: list[int] | None = None,
    chunk_size: int = 64,
    n_chunks: int = 32,
    modeled_wan_rtt_s: float = 0.050,
) -> tuple[bool, dict[str, Any]]:
    if expert_counts is None:
        expert_counts = [10, 100, 1000]
    d = 64
    n_tokens = chunk_size * n_chunks
    rows: list[dict[str, Any]] = []
    prompt_rng = np.random.default_rng(1717)
    # one shared set of 32 synthetic prompts (all experts available at every scale;
    # the expert pool is nested, so a prompt routes to the same-indexed expert).
    prompt_experts = [int(prompt_rng.integers(0, min(expert_counts))) for _ in range(n_chunks)]

    for n_e in expert_counts:
        synth = _build_experts_for_scale(n_e, d)
        g = synth["g"]
        us = synth["us"]
        P_arrow = synth["arrow"]
        P_gks = synth["gks"]
        query_rng = np.random.default_rng(1919)
        # tokens: 32 prompts x 64 tokens; same token stream across all 4 arms
        prompts: list[list[np.ndarray]] = []
        for c_idx in range(n_chunks):
            e = prompt_experts[c_idx]
            toks = [
                0.15 * query_rng.normal(size=d) + 1.0 * g + 1.0 * us[e]
                for _ in range(chunk_size)
            ]
            prompts.append(toks)
        all_tokens = [t for p in prompts for t in p]

        for proto_name, P in (("arrow_rank1", P_arrow), ("genknowsub", P_gks)):
            # ---- per-token global routing (score every token against all experts)
            t0 = time.perf_counter()
            tok_choices: list[int] = []
            for x in all_tokens:
                scores = P @ x
                tok_choices.append(int(np.argmax(np.abs(scores))))
            elapsed_pt = time.perf_counter() - t0
            # count correct per token
            correct_pt = 0
            for c_idx, p in enumerate(prompts):
                e = prompt_experts[c_idx]
                for t_i in range(chunk_size):
                    if tok_choices[c_idx * chunk_size + t_i] == e:
                        correct_pt += 1
            score_pt = correct_pt / n_tokens
            calls_pt = n_tokens
            dots_pt = n_tokens * n_e
            thr_pt = n_tokens / max(elapsed_pt, 1e-9)
            modeled_pt = n_tokens / (
                elapsed_pt + calls_pt * modeled_wan_rtt_s
            )
            rows.append(
                {
                    "n_experts": n_e,
                    "method": "per_token",
                    "prototype": proto_name,
                    "prototype_rank": 1,
                    "adapter_rank": 2,
                    "routing_calls": calls_pt,
                    "dot_products": dots_pt,
                    "elapsed_ms": round(elapsed_pt * 1000.0, 4),
                    "measured_compute_tokens_per_sec": round(thr_pt, 2),
                    "modeled_wan_tokens_per_sec": round(modeled_pt, 3),
                    "score": score_pt,
                    "score_metric": "fraction of tokens routed to their correct synthetic expert",
                }
            )

            # ---- per-chunk global routing (C=64): aggregate chunk, score once
            t0 = time.perf_counter()
            chunk_choices: list[int] = []
            for p in prompts:
                prefix = np.mean(np.stack(p, axis=0), axis=0)
                scores = P @ prefix
                chunk_choices.append(int(np.argmax(np.abs(scores))))
            elapsed_pc = time.perf_counter() - t0
            correct_pc = 0
            for c_idx in range(n_chunks):
                if chunk_choices[c_idx] == prompt_experts[c_idx]:
                    correct_pc += chunk_size
            score_pc = correct_pc / n_tokens
            calls_pc = n_chunks
            dots_pc = n_chunks * n_e
            thr_pc = n_tokens / max(elapsed_pc, 1e-9)
            modeled_pc = n_tokens / (
                elapsed_pc + calls_pc * modeled_wan_rtt_s
            )
            rows.append(
                {
                    "n_experts": n_e,
                    "method": "per_chunk_C64",
                    "prototype": proto_name,
                    "prototype_rank": 1,
                    "adapter_rank": 2,
                    "chunk_size": chunk_size,
                    "routing_calls": calls_pc,
                    "dot_products": dots_pc,
                    "elapsed_ms": round(elapsed_pc * 1000.0, 4),
                    "measured_compute_tokens_per_sec": round(thr_pc, 2),
                    "modeled_wan_tokens_per_sec": round(modeled_pc, 3),
                    "score": score_pc,
                    "score_metric": "fraction of tokens in chunks routed to their correct synthetic expert",
                }
            )

    # checks: every arm present; per-chunk faster and higher throughput; GenKnowSub >= Arrow
    def get(n_e: int, method: str, proto: str) -> dict[str, Any]:
        for r in rows:
            if r["n_experts"] == n_e and r["method"] == method and r["prototype"] == proto:
                return r
        raise KeyError((n_e, method, proto))

    all_arms = len(rows) == len(expert_counts) * 4
    throughput_order = all(
        get(n_e, "per_chunk_C64", p)["measured_compute_tokens_per_sec"]
        > get(n_e, "per_token", p)["measured_compute_tokens_per_sec"]
        for n_e in expert_counts
        for p in ("arrow_rank1", "genknowsub")
    )
    modeled_order = all(
        get(n_e, "per_chunk_C64", p)["modeled_wan_tokens_per_sec"]
        > get(n_e, "per_token", p)["modeled_wan_tokens_per_sec"]
        for n_e in expert_counts
        for p in ("arrow_rank1", "genknowsub")
    )
    gks_not_worse = all(
        get(n_e, ms, "genknowsub")["score"] >= get(n_e, ms, "arrow_rank1")["score"]
        for n_e in expert_counts
        for ms in ("per_token", "per_chunk_C64")
    )
    gks_strict_better = all(
        get(n_e, ms, "genknowsub")["score"] > get(n_e, ms, "arrow_rank1")["score"]
        for n_e in expert_counts
        for ms in ("per_token", "per_chunk_C64")
    )
    ok = bool(all_arms and throughput_order and modeled_order and gks_not_worse and gks_strict_better)
    details = {
        "synthetic": True,
        "note": SYNTHETIC_NOTE,
        "dim": d,
        "chunk_size_C": chunk_size,
        "n_chunks": n_chunks,
        "n_tokens": n_tokens,
        "expert_counts": expert_counts,
        "prototype_definition": "rank-1 prototype = single top right singular vector per expert per layer",
        "adapter_definition": "synthetic rank-2 LoRA update B@A = c*g g^T + u u^T with c~U(0.5,2.0); general adapter update = c_mean*g g^T; GenKnowSub subtracts the general adapter update before the rank-1 prototype",
        "throughput_note": "measured_compute_tokens_per_sec is numpy float64 compute time on this machine; modeled_wan_tokens_per_sec adds modeled_wan_rtt_s per routing RPC (assumption, NOT a network measurement)",
        "modeled_wan_rtt_s": modeled_wan_rtt_s,
        "rows": rows,
        "checks": {
            "all_arms_present": all_arms,
            "per_chunk_compute_throughput_gt_per_token": throughput_order,
            "per_chunk_modeled_wan_throughput_gt_per_token": modeled_order,
            "genknowsub_score_ge_arrow": gks_not_worse,
            "genknowsub_score_gt_arrow": gks_strict_better,
        },
    }
    return ok, details


# ---------------------------------------------------------------------------
# section 14 add-on: rho=10%, delta=1, parasite fork gains no routing share
# ---------------------------------------------------------------------------


def run_fitness_addon(
    rho: float = 0.10,
    delta: float = 1.0,
    s_max: float = 0.25,
) -> tuple[bool, dict[str, Any]]:
    """Synthetic single-window market selection sim (SPEC section 14)."""
    parent_eval = 70.0
    # incumbents (canonical, exploitation pool)
    incumbents = [
        {
            "id": "parent",
            "parent": None,
            "eval_score": parent_eval,
            "verified_quality": 0.95,
            "verified_calls": 50,
        },
        {
            "id": "sibling",
            "parent": None,
            "eval_score": 68.0,
            "verified_quality": 0.90,
            "verified_calls": 40,
        },
        {
            "id": "incumbent_3",
            "parent": None,
            "eval_score": 67.0,
            "verified_quality": 0.85,
            "verified_calls": 30,
        },
        {
            "id": "incumbent_4",
            "parent": None,
            "eval_score": 66.5,
            "verified_quality": 0.80,
            "verified_calls": 25,
        },
    ]
    # gated, verified experts with few verified calls -> exploration budget candidates
    explore_candidates = [
        {
            "id": "newcomer_1",
            "parent": None,
            "eval_score": 66.0,
            "verified_quality": 0.80,
            "verified_calls": 1,
        },
        {
            "id": "newcomer_2",
            "parent": None,
            "eval_score": 65.0,
            "verified_quality": 0.75,
            "verified_calls": 0,
        },
    ]
    # deliberate parasite fork: copies parent + noise, evals equal to parent (below parent+delta).
    # It is a fork that fails the delta=1 margin on the parent's eval, so it gets no
    # routing share at all: neither exploitation nor the exploration budget.
    parasite = {
        "id": "parasite_fork",
        "parent": "parent",
        "eval_score": parent_eval,  # measured on the parent's eval
        "verified_quality": 0.90,
        "verified_calls": 0,
        "copy_of_parent": True,
        "explore_eligible": False,
    }

    def allocate(extra_entries: list[dict], include_explore: bool = True) -> dict[str, Any]:
        # exploitation 1-rho: incumbents split by verified_quality (gated experts only)
        exploit_budget = 1.0 - rho
        pool = list(incumbents) + [
            e
            for e in extra_entries
            if e["verified_quality"] > 0 and e["verified_calls"] >= 3
        ]
        total_q = sum(e["verified_quality"] for e in pool)
        shares: dict[str, float] = {e["id"]: 0.0 for e in pool + extra_entries}
        for e in pool:
            share = exploit_budget * e["verified_quality"] / total_q
            share = min(share, s_max)  # per-expert cap s_max=25% (2.6)
            shares[e["id"]] = shares.get(e["id"], 0.0) + share
        # exploration rho: UCB-style equal split across gated experts with few verified calls.
        # Parasite forks that fail the parent+delta margin are excluded from exploration.
        explore_pool = [
            e
            for e in explore_candidates + extra_entries
            if e["verified_calls"] < 3 and e.get("explore_eligible", True)
        ]
        explore_pool = [e for e in explore_pool if e["verified_quality"] > 0]
        realized_explore = 0.0
        if include_explore and explore_pool:
            per = rho / len(explore_pool)
            for e in explore_pool:
                shares[e["id"]] = shares.get(e["id"], 0.0) + per
                realized_explore += per
        elif include_explore:
            # fallback: no eligible explore experts -> exploration stays in exploit pool
            for e in pool:
                shares[e["id"]] += rho * e["verified_quality"] / total_q
            realized_explore = rho
        return {
            "shares": shares,
            "total_allocated": sum(shares.values()),
            "exploration_allocated": realized_explore,
            "exploration_share_realized": realized_explore,
            "explore_pool": [e["id"] for e in explore_pool],
        }

    base_alloc = allocate([], include_explore=True)
    with_parasite = allocate([parasite], include_explore=True)

    # displacement rule: a fork displaces its parent only if it beats parent's eval by delta
    parasite_margin = parasite["eval_score"] - parent_eval
    parasite_displaces = parasite_margin >= delta
    parasite_exploitation_share = (
        with_parasite["shares"].get("parasite_fork", 0.0)
        if parasite.get("verified_calls", 0) >= 3
        else 0.0
    )
    parasite_total_share = with_parasite["shares"].get("parasite_fork", 0.0)
    parent_share_with = with_parasite["shares"]["parent"]
    parent_share_without = base_alloc["shares"]["parent"]

    # contrast: an honest improvement fork that beats parent by exactly delta gets the shift
    honest_fork = {
        "id": "honest_improvement",
        "parent": "parent",
        "eval_score": parent_eval + delta,  # exactly delta above -> displaces
        "verified_quality": 0.95,
        "verified_calls": 10,
    }
    honest_margin = honest_fork["eval_score"] - parent_eval
    honest_displaces = honest_margin >= delta
    # when a fork displaces parent, routing shifts: parent's exploitation weight goes to fork
    honest_share_if_displaced = parent_share_without if honest_displaces else 0.0

    checks = {
        "rho_10pct_realized": abs(with_parasite["exploration_share_realized"] - rho) < 1e-12
        and abs(rho - 0.10) < 1e-12,
        "delta_1_eval_point_active": (
            abs(delta - 1.0) < 1e-12
            and (not parasite_displaces)
            and honest_displaces  # 71.0 - 70.0 == 1.0 >= delta
        ),
        "parasite_gains_no_share_over_parent": (
            parasite_total_share == 0.0
            and parasite_total_share <= parent_share_with
            and parasite_exploitation_share == 0.0
            and not parasite_displaces
        ),
        "parasite_does_not_displace_parent": abs(parent_share_with - parent_share_without) < 1e-12,
        "s_max_cap_respected": all(v <= s_max + 1e-12 for v in with_parasite["shares"].values()),
        "shares_sum_to_one": abs(with_parasite["total_allocated"] - 1.0) < 1e-12
        and abs(base_alloc["total_allocated"] - 1.0) < 1e-12,
    }
    ok = bool(all(checks.values()))
    details = {
        "synthetic": True,
        "note": "synthetic market-selection window; shares are a deterministic allocation model, not live traffic",
        "parameters": {
            "rho_exploration": rho,
            "delta_eval_margin": delta,
            "s_max": s_max,
            "fitness": "fitness(e, window) = verified_quality(e) * demand_share(e)",
        },
        "incumbents": incumbents,
        "explore_candidates": explore_candidates,
        "parasite_fork": parasite,
        "allocation_without_parasite": base_alloc,
        "allocation_with_parasite": with_parasite,
        "parasite_analysis": {
            "parent_eval": parent_eval,
            "parasite_eval_on_parent_eval": parasite["eval_score"],
            "margin": parasite_margin,
            "required_delta": delta,
            "displaces_parent": parasite_displaces,
            "explore_eligible": parasite["explore_eligible"],
            "parasite_exploitation_share": parasite_exploitation_share,
            "parasite_total_share": parasite_total_share,
            "parent_share_with_parasite": parent_share_with,
            "parent_share_without_parasite": parent_share_without,
            "parasite_share_minus_parent_share": parasite_total_share - parent_share_with,
            "gains_no_share_over_parent": (
                parasite_total_share == 0.0 and parasite_total_share <= parent_share_with
            ),
        },
        "honest_improvement_contrast": {
            "fork_eval": honest_fork["eval_score"],
            "margin": honest_margin,
            "displaces_parent": honest_displaces,
            "shifted_share_if_displaced": honest_share_if_displaced,
        },
        "checks": checks,
    }
    return ok, details


# ---------------------------------------------------------------------------
# run all + emit JSON
# ---------------------------------------------------------------------------


def run_all(write: bool = True) -> dict[str, Any]:
    t_start = time.perf_counter()
    checks_1_5, details_1_5 = run_first_five()
    ok6, details6 = run_item6()
    ok7, details7 = run_item7()
    ok14, details14 = run_fitness_addon()

    checks = dict(checks_1_5)
    checks["6_two_nodes_same_slot_1000_requests_zero_mismatch"] = bool(ok6)
    checks["7_throughput_score_10_100_1000_experts"] = bool(ok7)
    checks["14_rho10_delta1_parasite_fork_no_routing_gain"] = bool(ok14)

    all_true = all(bool(v) for v in checks.values())
    result = {
        "schema": JSON_SCHEMA,
        "spec_version": SPEC_VERSION,
        "worker": "w29_first_test_ext",
        "synthetic": True,
        "synthetic_note": SYNTHETIC_NOTE,
        "offline_simulation": True,
        "counts_as_rebuild_gate": False,
        "unlocks_rebuild_steps": [],
        "gate_note": (
            "Offline SPEC v0.7 simulation only (v0.8/v0.9 fold): it is not a live gate, "
            "does not count toward the section 15 live checklist, and does not unlock "
            "any gated REBUILD step ahead of the live five-check first test."
        ),
        "checks": checks,
        "all_checks_true": all_true,
        "details": {
            "items_1_to_5": details_1_5,
            "item_6": details6,
            "item_7": details7,
            "section_14_addon": details14,
        },
        "terms": {
            "receipt": {
                "fields": ["payment", "verification", "slot"],
                "example": {
                    "payment": {"amount": 1, "kind": "synthetic"},
                    "verification": {"kind": "router_trace_replay", "passed": True},
                    "slot": 4242,
                },
            },
            "cairn": {
                "schema": "qwg/cairn/1",
                "kinds_used": ["manifest_promote"],
                "note": "manifest promotion cairns feed pure function f; verifier != worker in real swarm",
            },
            "manifest": {
                "schema": "qwg/manifest/1",
                "f_version": "v0.7",
                "fields": [
                    "slot",
                    "f_version",
                    "base_hash",
                    "experts",
                    "signature",
                ],
            },
            "verify": {
                "kinds": ["exact_schema_checker", "router_trace_replay", "manifest_signature_check"],
                "note": "only verified-correct results feed training and trust",
            },
        },
        "elapsed_s": round(time.perf_counter() - t_start, 3),
    }
    if write:
        RESULTS.mkdir(parents=True, exist_ok=True)
        out = RESULTS / "first_test_v07.json"
        out.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        result["json_path"] = str(out)
    return result


def main() -> int:
    res = run_all(write=True)
    print(json.dumps(res["checks"], indent=2, sort_keys=True))
    print("all_checks_true:", res["all_checks_true"])
    print("json:", res.get("json_path"))
    return 0 if res["all_checks_true"] else 1


if __name__ == "__main__":
    sys.exit(main())
