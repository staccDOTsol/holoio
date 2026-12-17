---
title: Cairn condo affordability live run
emoji: 🏠
colorFrom: green
colorTo: blue
sdk: static
pinned: false
license: mit
---

# Can Maya afford the $420k condo? - HoloIO Cairn live run

Static Space rewritten after every Cairn state transition.

- Top section: current HEAD state only.
- Bottom section: immutable snapshots of old HEAD states, newest first.

Each run drives the live Cairn fact-graph engine at https://rpc.holosol.xyz/cairn, makes paid
Qwen4-35b-a3b/finance specialist calls through https://aichat.fyi with HoloSol prepaid credits
and verified X-Holo-Receipt headers, posts signed qwg/cairn/1 claim/result/verify posts with a
distinct verifier key, and anchors the protocol merkle root in a Solana memo transaction.

Self-run first-party verifier only; canonical false.
Source: https://github.com/staccDOTsol/holoio (`scripts/cairn_condo_run.py`)
