# A/B: NVIDIA-Nemotron-3.5-Decision-8B router vs live Arrow router

Both routers received the identical 16 fresh deterministic category prompts (seed 9109, one prompt per ungated live specialist category served by the ladder Arrow router). Candidate set: the same 16 Qwen3.5-0.8B categories.

Results (`results/decision_vs_arrow_ab.json`):

| Router | Correct | Accuracy | Latency per prompt |
|---|---:|---:|---:|
| Live Arrow router (`/holoio/ladder/route`, Arrow+trust two-hop) | 16/16 | 1.000 | ~1.1-1.6 s |
| NVIDIA-Nemotron-3.5-Decision-8B route (`/holoio/v1/decision/route`, 16 choice candidates, signed hr1 receipt) | 10/16 | 0.625 | ~10.0-11.2 s |

Every Decision-8B route call returned 200 with a valid hr1 receipt over the exact body; the first runs exposed the llama.cpp physical batch limit (512 tokens) which was raised to 1024 (`-b 1024 -ub 1024`) on both nodes before the clean A/B run.

Honest conclusion: Decision-8B can run an Arrow-like choice route with signed receipts and sensible probability distributions, but it does not beat the trained Arrow router on in-distribution category prompts (62.5% vs 100%) and is ~7x slower on CPU. Keep Arrow for production specialist routing; use Decision-8B for policy checks, escalation gates, tool selection, triage and cold-start domains without trained Arrow prototypes. Example Decision-8B miss: prompt "Fix the spelling and return only the corrected word: agressive" routed to `language` while expected was `language-fix`; it also confused alignment-research and some reasoning prompts.
