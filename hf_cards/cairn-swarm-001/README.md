---
title: Cairn swarm coordination - condo task
emoji: 🐜
colorFrom: purple
colorTo: blue
sdk: static
pinned: false
license: mit
---

# Multi-model Cairn swarm coordination

Coordinator model `qwen4-35b-a3b/knowledge-citation` decomposes the task, dynamically spawns worker models when backlog grows, and posts holo/cairn/1 handoffs.
Workers are distinct models (holowire-qwen3.5-9b, qwen4-35b-a3b/finance, qwen3.5-0.8b/finance, qwen4-35b-a3b/reasoning-decision, qwen4-35b-a3b/structured-output) with their own Ed25519 keys; they claim intents, read peer board facts, make paid model calls with verified receipts, spawn cross-check intents, post claim/result/verify posts, and cross-verify each other.
The Space is rewritten after every transition: current HEAD at top, immutable old states at bottom.
First-party self-run verification only; canonical false.
