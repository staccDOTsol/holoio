# SPEC v0.10 folded (SPEC_v10.md, now part of SPEC.md)
- §16 complexity table + 5 scaling fixes: client global hop on pooled layer-0 embeddings (not base), Merkle-leaved trace with root-only receipt, ANN+sample drift check O(E log E), manifest checkpoints every M windows, VRF-sampled weight challenges O(E·m/H).
- §16: keep A <= ~d/10 per node, spread rest via global hop.
- §10 add-on: measure local Arrow overhead at A=10/100/1000 and Merkle trace build at T=1024.
- Deploy blocker correction: root ssh to holosol-chi-1 (185.8.107.229) and holosol-lt-1 (84.32.151.122, ~/.ssh/id_ed25519) is available; ship X-Holo-Receipt in holo-gw, swap with .bak, restart, curl rpc.holosol.xyz, rollback on failure; find aichat.fyi origin and do the same. Gate 1 passes only on live curl. Push GitHub + HF after gate changes.
