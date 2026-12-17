# SPEC v0.12 folded (SPEC_v11.md file, now SPEC.md)
- One client hop (2.1 = §16 fix 1), one trace (2.3 Merkle root over deterministic CBOR leaves), conflict graph recomputable by f (2.9.12), paid challengers with bounty share beta (2.9.5, default 50%).
- Routing deterministic from (slot, prompt, seed, manifest); auditors recompute route and open sampled leaves.
- §10 item 6: two clients/two nodes same slot, 0 mismatches in global hop, local Arrow hop, trace roots across 1000 requests.
- §10 item 7: client global-hop latency + centroid size at 10/100/1000 experts.
