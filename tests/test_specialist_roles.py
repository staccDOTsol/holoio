from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from swarm.specialist_roles import (
    PersonalLane,
    TransportSpec,
    TransportSpecialist,
    domain_for_user,
    evaluate_change,
    lean_kernel_info,
    pubhex,
    verify_lean_proof,
    verify_nash_cairn,
    verify_obj,
)


def _key(seed: bytes) -> Ed25519PrivateKey:
    return Ed25519PrivateKey.from_private_bytes(seed)


def test_personal_lane_private_domain_and_isolation():
    k1, k2 = _key(b"u1" * 16), _key(b"u2" * 16)
    lane = PersonalLane()
    r1 = lane.register_adapter(k1, "Qwen3.5-0.8B", "finance", 8601, "a" * 64, training_records=12)
    r2 = lane.register_adapter(k2, "Qwen3.5-0.8B", "finance", 8601, "b" * 64)
    assert r1["domain"] == "user:" + pubhex(k1)
    assert r2["domain"] == "user:" + pubhex(k2)
    assert r1["id"] != r2["id"] and r1["private"] and r2["private"]
    man = lane.export_private_manifest(pubhex(k1))
    assert verify_obj(man) and man["domain"] == "user:" + pubhex(k1)
    assert lane.get_adapter(pubhex(k1), r1["id"])["adapter_sha256"] == "a" * 64
    try:
        lane.get_adapter(pubhex(k2), r1["id"])
        raise AssertionError("cross-user access must fail")
    except PermissionError:
        pass
    assert PersonalLane.public_manifest([r1, {"id": "pub", "private": False, "domain": "solana-idl"}]) == [{"id": "pub", "private": False, "domain": "solana-idl"}]
    assert r1["memory"]["bounds"] == "gpu_cache_only" and r1["memory"]["host_storage_bounded"] is False and r1["memory"]["reread_time_bounded"] is False
    try:
        domain_for_user("nothex")
        raise AssertionError("bad pubkey must fail")
    except ValueError:
        pass


def test_transport_specialist_scoring_anchorers_and_noncanonical():
    sp = TransportSpecialist(name="agent-a")
    sp.add_transport(TransportSpec("ws", latency_ms=80, cost_usd=0.00005, reach=0.95, censorship_risk=0.05))
    sp.add_transport(TransportSpec("censored-cheap", latency_ms=60, cost_usd=0.0, reach=0.6, censorship_risk=0.9))
    assert sp.canonical is False
    assert sp.pick_transport() == "ws"
    assert sp.pick_transport(max_censorship=0.1) == "ws"
    sp.record_anchor("ws", True, 4.0)
    sp.record_anchor("ws", True, 6.0)
    assert sp.transports["ws"].anchors == 2 and sp.transports["ws"].anchor_rate > 0.3
    before = sp.transports["ws"].anchor_rate
    sp.record_anchor("ws", False, 0.0, alpha=0.5)
    assert sp.transports["ws"].anchor_rate == round((1 - 0.5) * before, 6) and sp.transports["ws"].anchor_rate < before
    assert sp.pick_anchorer({"slow": {"anchor_rate": 0.9, "mean_time_to_anchor_s": 300}, "fast": {"anchor_rate": 0.8, "mean_time_to_anchor_s": 5}}) == "fast"
    other = TransportSpecialist(name="agent-b")
    assert other.publish_scores()["canonical"] is False
    assert sp.publish_scores()["transports"]["ws"] > sp.publish_scores()["transports"]["censored-cheap"]


def test_nash_specialist_blocks_profitable_deviation_and_verifies():
    key = _key(b"nash" * 8)
    good = evaluate_change(key, "fee-split-v2", {"phi": 0.2}, honest_payoff=1.0, deviations=[{"name": "withhold", "payoff": 0.9}, {"name": "honest-copy", "payoff": 1.0}])
    assert good["domain"] == "nash" and good["kind"] == "nash" and good["blocked"] is False and good["ships"] is True
    assert verify_nash_cairn(good)
    bad = evaluate_change(key, "fee-split-v3", {"phi": 0.5}, honest_payoff=1.0, deviations=[{"name": "steal-fees", "payoff": 1.4}])
    assert bad["blocked"] is True and bad["ships"] is False and bad["profitable"] == ["steal-fees"]
    assert verify_nash_cairn(bad)
    assert verify_nash_cairn(dict(bad, blocked=False)) is False
    if lean_kernel_info()["lean_available"]:
        verified = dict(good, assigned_verifier=pubhex(_key(b"v" * 32)), verification="verified")
        # signature now invalid after mutation, so re-verify only structural check path with original false
        assert verify_nash_cairn(good, assigned_verifier_pubkey=pubhex(_key(b"v" * 32))) is False


def test_leanify_kernel_verifies_valid_and_rejects_invalid_proof():
    info = lean_kernel_info()
    assert len(info["kernel_hash"]) == 64 and info["version"]
    if not info["lean_available"]:
        return
    key = _key(b"lean" * 8)
    good = verify_lean_proof("theorem holoio_test : 1 + 1 = 2 := rfl\n", key=key, slot=7)
    assert good["ok"] is True and good["domain"] == "lean4" and good["kind"] == "verify"
    assert good["statement"] == "the proof checks under kernel hash " + good["kernel_hash"]
    assert good["slot"] == 7 and good["canonical"] is False and verify_obj(good)
    bad = verify_lean_proof("theorem holoio_bad : 1 + 1 = 3 := rfl\n", key=key)
    assert bad["ok"] is False and bad["exit_code"] != 0 and verify_obj(bad)
