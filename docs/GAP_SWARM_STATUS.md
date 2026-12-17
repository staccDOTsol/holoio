# Gap swarm status 2026-12-17 (updated 21:47:46Z)

- Total SPEC reindex non-pass gap items: 81 (55 partial, 23 miss, 3 blocked) — baseline `results/spec_reindex.json`.
- Gap RESULTs collected locally: **33** (`fleet/20261217/gaps/<worker>/RESULT.md`), proposed statuses: {'blocked': 1, 'partial': 27, 'miss': 2, 'unknown': 2, 'pass': 1} (not auto-merged as live passes).
- Workers: chi-1 chi2 queue running remaining gap items (57 launched, concurrency 5, timeout 1200s); lt-1 had 21 done / 9 running / 11 no_result before reboot; requeue lt-1 remaining on chi-1 after chi2 drains.
- Fleet: w54 wholestack rc=0 (36 releases/284 assets, fleet/20261217/w54); w55 native Grok Bot UI rc=0 all_checks_true=true (fleet/20261217/w55).

## Collected worker RESULTs (proposed statuses)

- gap_b07: proposed blocked (6966 bytes) — # RESULT - gap_b07 (SPEC item B07, section 11)
- gap_cn3: proposed partial (6164 bytes) — # RESULT — gap_cn3 / CN3 (SPEC section 13)
- gap_cn6: proposed partial (7276 bytes) — # RESULT — gap_cn6 (CN6 disputes)
- gap_g01: proposed miss (6315 bytes) — # gap_g01 — RESULT (G01 frontier scoreboard)
- gap_g02: proposed partial (7992 bytes) — # RESULT — gap_g02 (SPEC item G02)
- gap_g03: proposed partial (7470 bytes) — # RESULT — G03
- gap_g04: proposed unknown (8658 bytes) — # RESULT — gap_g04 (G04 Goal: every bench row reports score, USD cost/item and per correct
- gap_g07: proposed partial (7586 bytes) — # RESULT — gap_g07 (SPEC Goal item G07)
- gap_g10: proposed partial (7350 bytes) — # RESULT — gap_g10 (G10)
- gap_g14: proposed partial (7301 bytes) — # RESULT — gap_g14 (G14: Ladder order / no skip / no concurrent rung training)
- gap_i11: proposed partial (9161 bytes) — # RESULT — gap_i11 / I11
- gap_io25: proposed partial (7682 bytes) — # RESULT — gap_io25 / IO25
- gap_k01: proposed partial (5449 bytes) — # gap_k01 — K01 result
- gap_k03: proposed partial (6586 bytes) — # RESULT — gap_k03 (K03)
- gap_k04: proposed pass (10352 bytes) — # K04 — Cairn tier: staked keys get swarm rate limits; anonymous public limits live
- gap_k06: proposed partial (7389 bytes) — # RESULT — K06
- gap_k07: proposed partial (8116 bytes) — # K07 RESULT — pump.fun launch verification
- gap_k09: proposed partial (9321 bytes) — # K09 result — gap_k09
- gap_l11: proposed partial (8398 bytes) — # RESULT.md — gap_l11 (SPEC L11)
- gap_lg04: proposed partial (5616 bytes) — # RESULT — LG04 (Payments and burn)
- gap_m06: proposed miss (8337 bytes) — # RESULT — gap_m06 (M06 HoloIO-4 ~150M publish bar)
- gap_m07: proposed partial (7229 bytes) — # RESULT — gap_m07 / M07
- gap_m08: proposed partial (8109 bytes) — # M08 — Compute/budget rules (gap_m08)
- gap_m11: proposed partial (6849 bytes) — # gap_m11 — M11 RESULT
- gap_m14: proposed partial (5068 bytes) — # RESULT — gap_m14 / M14
- gap_m18: proposed partial (7744 bytes) — # M18 Result — gap_m18
- gap_or13: proposed partial (7335 bytes) — # RESULT — gap_or13 / OR13
- gap_pt1: proposed partial (8964 bytes) — # gap_pt1 — PT1 RESULT
- gap_pt3: proposed partial (7433 bytes) — # RESULT — gap_pt3 (PT3)
- gap_r19: proposed unknown (8959 bytes) — # RESULT — gap_r19
- gap_rt02: proposed partial (7702 bytes) — # RT02 — Sub-credit quotes and exact micro-USD rounding
- gap_w03: proposed partial (10595 bytes) — # W03 RESULT — XSTest/OR-Bench-Hard refusal harness (Wave2 local/sim)
- gap_w06: proposed partial (8289 bytes) — # RESULT — W06 (Wave2 verifier audit pipeline)
