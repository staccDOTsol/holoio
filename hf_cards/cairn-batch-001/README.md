---
title: Cairn recursive batch run - 57 unique items
emoji: 🧗
colorFrom: purple
colorTo: blue
sdk: static
pinned: false
license: mit
---

# 57 unique questions through the recursive persistent Cairn run API

Static Space rewritten after every state transition: current HEAD at top,
immutable snapshots of old HEAD states at the bottom, newest first.

Each item was queued through `POST /cairn/runs` on https://rpc.holosol.xyz/cairn with a plan,
four growing worker agents (intake, analyst, verdict, synthesizer), one paid model call
through https://aichat.fyi charged to a HoloSol prepaid key, signed protocol cairns
(claim / result / verify with distinct keys), and a final Solana memo anchor of the
protocol merkle root.

The server keeper follows the `next_calls` returned by each API response recursively until
the project completes. Callers can peek progress via `/runs/{id}/progress`, `/stream`,
`/board`, `/workers`, `/charges`, `/plan`, `/events`, `/hints`, `/stats`.

All external-world figures are candidate-supplied or stated scenario assumptions;
arithmetic is verified, external data was not live-fetched. Self-run first-party verifier,
canonical false. Source: https://github.com/staccDOTsol/holoio (`scripts/cairn_batch_run.py`)
