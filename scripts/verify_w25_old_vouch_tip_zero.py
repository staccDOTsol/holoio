"""Independent check for REBUILD v2 step 2: old vouch/tip posts (pre- and post-schema)
must score ZERO — never verify evidence, trust, or bond — while a real qwg/cairn/1
verify cairn does move trust. Run against a copy of w25 graph_bus.py.
"""
from __future__ import annotations
import importlib.util, json, pathlib, sys, time

ROOT = pathlib.Path(__file__).resolve().parent.parent
gb_path = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "results" / "w25_probe" / "graph_bus.py"
spec = importlib.util.spec_from_file_location("w25_graph_bus", gb_path)
g = importlib.util.module_from_spec(spec); spec.loader.exec_module(g)

class Clock:
    def __init__(self): self.t = 1_600_000_000.0
    def __call__(self): return self.t
    def advance(self, s): self.t += s

clock = Clock()
worker = g.key_from_seed("probe/worker", "worker")
vbad = g.key_from_seed("probe/verifier-bad", "vbad")
va = g.key_from_seed("probe/verifier-a", "va")
vb = g.key_from_seed("probe/verifier-b", "vb")
old = g.key_from_seed("probe/legacy-old", "old")
registry = {worker.pubkey_hex, vbad.pubkey_hex, va.pubkey_hex, vb.pubkey_hex}
bus = g.GraphBus(registry=registry, clock=clock)

# 1) Pre-schema old vouch + old tip inscribed on graph (legacy)
h_vouch_old = g.post_hash(bus.graph.seed_legacy(json.dumps({"kind": "vouch", "vouched": worker.pubkey_hex, "what": "verify", "score": {"value": 1.0, "eval_set": "ab"*32}}, separators=(",", ":")), old, bits=20, reason="legacy_vouch"))
h_tip_old = g.post_hash(bus.graph.seed_legacy(json.dumps({"kind": "tip", "to": vbad.pubkey_hex, "amount": 500}), old, bits=20, reason="legacy_tip"))
f_pre = bus.f_read()

# 2) Schema ships: make real bond/claim/result; relay drains; eval set + task
eval_set = bus.store.put({"schema": g.EVALSET_SCHEMA, "name": "probe", "slots": [1000, 1150]})
task = bus.store.put({"schema": g.TASK_SCHEMA, "domain": "probe", "spec": "x", "slot": 1000})
posts = {}
posts["bond_worker"] = bus.post_bond(worker, 100, slot=1000)
posts["bond_va"] = bus.post_bond(va, 100, slot=1000)
posts["bond_vb"] = bus.post_bond(vb, 100, slot=1000)
posts["bond_vbad"] = bus.post_bond(vbad, 100, slot=1000)
posts["claim"] = bus.post_claim(worker, task, lease=10, slot=1000)
claim_h = g.cairn_hash_of_post(posts["claim"])
clock.advance(g.ANON_WINDOW_SECONDS + 1)
posts["result"] = bus.post_result(worker, task, claim_h, eval_set, 0.9, slot=1000)
result_h = g.cairn_hash_of_post(posts["result"])
relay = g.RelayNode(coins=100, env={"QWG_RELAY": "1", "QWG_RELAY_PAY": "1"}, graph=bus.graph)
bus.pump(relay)

# 3) AFTER schema ships, someone posts NEW old-style vouch/tip social texts (non-cairn)
for name, text in [
    ("vouch_post_schema", json.dumps({"kind": "vouch", "vouched": result_h, "what": "verify", "score": {"value": 1.0, "eval_set": eval_set}}, separators=(",", ":"))),
    ("tip_post_schema", json.dumps({"kind": "tip", "to": worker.pubkey_hex, "amount": 9999}, separators=(",", ":"))),
    ("wrong_schema_verify", g.canonical_json({"schema": "qwg/cairn/0", "kind": "verify", "task": task, "prev": result_h, "slot": 1000, "body": bus.store.put({"x": 1}), "score": {"value": 1.0, "eval_set": eval_set}}).decode()),
]:
    p = bus.post_text(old, text) if False else None
    # post as swarm-registered key (old is not registered; use tx via graph submit with right bits) -> use seed+inscribe through graph directly after PoW
    post = g.make_post(text, old, bits=20)
    bus.graph._inscribe(post)
    bus.ingest(post)

f_no_verify = bus.f_read()

# 4) Control: fresh qwg/cairn/1 verify cairn from staked verifier va (not worker)
ver_post = bus.post_verify(va, task, result_h, eval_set, 0.9, slot=1000)
bus.pump(relay)
f_with_verify = bus.f_read()

# Explicit old vouch/tip score: none of the legacy/non-cairn hashes may appear in evidence/trust/bonds
old_hashes = {h_vouch_old, h_tip_old}
# collect any non-cairn post hashes we inscribed
noncairn_hashes = {g.post_hash(p) for p in bus.graph.posts if g.parse_cairn_text(p["text"]) is None}
verify_hashes = {v["verify"] for v in f_with_verify.get("verify_evidence", [])}
result = {
    "legacy_vouch_hash": h_vouch_old, "legacy_tip_hash": h_tip_old,
    "non_cairn_posts_inscribed": sorted(noncairn_hashes),
    "pre_schema": {"verify_evidence": len(f_pre.get("verify_evidence", [])), "trust": f_pre.get("trust", {}), "bonds": f_pre.get("bonds", {}), "legacy_ignored": f_pre.get("counts", {}).get("legacy_ignored")},
    "post_schema_old_vouch_tip": {"verify_evidence": len(f_no_verify.get("verify_evidence", [])), "trust": f_no_verify.get("trust", {}), "bonds": f_no_verify.get("bonds", {}), "non_cairn_ignored": f_no_verify.get("counts", {}).get("non_cairn_ignored")},
    "old_posts_in_verify_evidence": sorted((old_hashes | noncairn_hashes) & verify_hashes),
    "old_posts_score_zero": len((old_hashes | noncairn_hashes) & verify_hashes) == 0,
    "combined_no_verify_score_zero": len(f_no_verify.get("verify_evidence", [])) == 0 and f_no_verify.get("trust", {}) == {},
    "control_after_real_verify": {"verify_evidence_n": len(f_with_verify.get("verify_evidence", [])), "verify_hashes": sorted(verify_hashes), "trust": f_with_verify.get("trust", {})},
    "control_verify_only_counts": verify_hashes == {g.cairn_hash_of_post(ver_post)},
    "all_checks": (
        len(f_pre.get("verify_evidence", [])) == 0 and f_pre.get("trust", {}) == {}
        and len(f_no_verify.get("verify_evidence", [])) == 0 and f_no_verify.get("trust", {}) == {}
        and len((old_hashes | noncairn_hashes) & verify_hashes) == 0
        and verify_hashes == {g.cairn_hash_of_post(ver_post)}
        and len(f_with_verify.get("verify_evidence", [])) == 1
    ),
}
outp = ROOT / "results" / "e2e" / "w25_old_vouch_tip_zero.json"
outp.parent.mkdir(parents=True, exist_ok=True)
outp.write_text(json.dumps(result, indent=2))
print(json.dumps(result, indent=2))
sys.exit(0 if result["all_checks"] else 1)
