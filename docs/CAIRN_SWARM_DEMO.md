# Cairn multi-model swarm demo (cairn-swarm-001)

Space: https://huggingface.co/spaces/staccs/cairn-swarm-001 (raw https://staccs-cairn-swarm-001.static.hf.space/)
Evidence: results/cairn_swarm_demo/run.json, results/cairn_swarm_demo/index.html
Script: scripts/cairn_swarm_demo.py

## What runs

Task: "Can Maya afford the $420k condo?" with a coordinator and dynamically growing worker pool.

- Coordinator model: qwen4-35b-a3b/knowledge-citation (own Ed25519 key). It decomposes the task into 4 initial intents, reads open backlog, calls its own model to decide spawn count, spawns workers, posts holo/cairn/1 handoff updates on shared master task, and finally synthesizes/completes the project.
- Worker models (each distinct, each own Ed25519 key, growing 1 -> 4 -> 5):
  - w1 holowire-qwen3.5-9b
  - w2 qwen4-35b-a3b/finance
  - w3 qwen3.5-0.8b/finance
  - w4 qwen4-35b-a3b/reasoning-decision
  - w5 qwen4-35b-a3b/structured-output
- Worker flow: claim intent by heartbeat -> read shared board facts from peers -> paid model call via aichat.fyi with verified receipt -> conclude engine fact -> post holo/cairn/1 claim + result -> spawn follow-up cross-check intent (workers spawn more work) -> another worker claims the cross-check, reads peer finding, and posts a distinct-key verify on the original task.
- Growth: coordinator starts with w1; backlog 4 open intents -> coordinator model spawns 3 more (w2-w4); workers spawn cross-check intents -> coordinator model spawns w5 (5 workers total, 6 distinct models including coordinator).
- Coordination updates: 26 holo/cairn/1 posts across 9 tasks (4 original subtasks + 4 cross-check subtasks + master coordination task); 5 tasks verified_unconfirmed via distinct worker keys; master task verified by w5.

## Result

- Workers grown: 5 (spawned by coordinator model decision); distinct models: 6
- Paid calls: 12, receipts verified: 12/12, credits charged 24, quote total 1329 micro-USD
- Engine facts: 8 derived facts + origin/goal; project completed by coordinator synthesis
- Protocol posts: 26, tasks: 9, verified tasks: 5
- Solana anchor: root c2ee52e9...84b386, tx 2tDytpXNY9FZs6XZ2i1bedqLWBqWHjKPz1wXzeCnpS2cKdj9ST59rfjpYnziaGsZNHFJCHXvwahQMp7HtftA3p8U, slot 482576732, memo matches on-chain
- HF Space: 40 state commits, current HEAD at top, 39 old snapshots at bottom, updated on every claim/call/result/spawn/verify/anchor state

## Honest limits

- Model findings are LLM outputs and can contain arithmetic errors; workers cross-check each other and coordinator synthesizes, but first-party self-run only, canonical=false.
- Worker execution is sequenced across models (roster grows and posts to shared boards/protocol), not simultaneously concurrent processes.
