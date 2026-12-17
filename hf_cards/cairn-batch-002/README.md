---
title: Cairn research batch 002 - live sources, paid multi-step
emoji: 🔬
colorFrom: green
colorTo: blue
sdk: static
pinned: false
license: mit
---

# 57 items researched with live primary sources

Static Space rewritten after every state transition: current HEAD at top, immutable
snapshots of old HEAD states at bottom, newest first.

Each item runs in the Cairn research_mode run API:
- origin contains no pre-baked figures or scenario inputs
- four paid model steps per item: intake, analyst, verdict, synthesizer
- every step fetches live primary sources (HTTP fetch and/or Solana JSON-RPC)
- completion is gated server-side on live source citations for every fact step and
  valid paid receipts with positive micro-USD quotes
- signed holo/cairn/1 claim/result/verify posts use distinct worker and verifier keys
- batch protocol merkle root anchored in a Solana memo

Self-run first-party verification only; canonical false. Model outputs can contain
errors; every fact links to fetched source URLs and sha256 hashes for independent checks.
Source: https://github.com/staccDOTsol/holoio (`scripts/cairn_research_batch.py`)
