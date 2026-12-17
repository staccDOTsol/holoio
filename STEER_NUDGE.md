# STEER — REBUILD v0.2 (2026-12-17)
Read REBUILD_v2.md. Corrections:
1. qwencoin chain is Sybil cost + expert_hash anchor only, NOT proof of serving weights. Serving proof = SPEC 7 slot-seeded challenge/logit hash/latency bound on answering endpoint. Step 6: measure PoW cost per expert at 10 and 100 experts first; header rule only if it scales.
2. f reads ONLY posts with schema qwg/cairn/1. Old vouches, tips, social posts are NEVER verify even after schema ships. Stake enters verifier bond only via a fresh cairn. verify is a cairn kind with score+eval-set hash; vouch stays social/ignored.
3. Order is gated: step N starts only after step N-1 has a passing named check (not exit/RESULT.md). Step 4 gate = five SPEC 10 first-test checks.
4. Parked until prior gates pass: w21, w22, w23, w25. w24 narrowed to PoW cost measurement only.
5. RESULT.md != check passed; every merged module must have its tests rerun by main agent.
