# Bench digest (section 20.2)

Live page: https://holoio.app/bench (Cloudflare Worker holoio + static assets).
Evidence: results/bench_digest_live_check.json.

Digest lines rendered from cycle JSON:
1. Running/cycle id/status and suites done of index, items scored of total.
2. Model, seed, box, USD so far, self-run note.
3. Protocol passed/rows summary, counts line (outside, HoloIO only, harness pending, not matched yet).
4. Biggest change since last finished cycle as a number, no adjective: the site fetches /api/bench/cycles, selects the latest finished cycle before the current one, computes the largest absolute delta across numeric metrics (items scored, suites done, protocol passed, protocol rows, HoloIO only, harness pending, not matched, outside), and renders `<signed delta> <metric> since last finished cycle <cycle_id>.`

Previous finished cycle: archived real cycle `20261217T032155Z` from `results/bench_cycle_holoio1_v045.json` is seeded at `/mnt/holosol/bench/cycles/20261217T032155Z/cycle.json` on lt-1 (12 suites, 446 items, protocol 396/436). Live `/holoio/v1/bench/cycles` lists it with status finished.

Row lines: description from fixed per-suite description file (all under 15 words), Passed column shows `passed/total (percent%)`, harness/shots/overlap meta line, failed items link.

Deploy: `npm run build`, `npm run uat` (1332/1332 checks passed), `wrangler deploy` (version 5975061a-1d9a-44be-9b1c-c2a8202397e8).

Pending-row display update: unscored rows now render "harness pending" (when harness pending) or "not scored" in the Passed column instead of blank; scored rows keep `passed/total (percent%)`. UAT updated and passes 1332/1332; deployed worker version d4694260; live check results/bench_bd07_live_check.json.

Frontier citation metadata (G09): every live bench row carries `frontier_citation` with `cited`, `status`, `source_url`, `source_date`, `harness_settings`, `scored_as_frontier`. Script `scripts/bench_frontier_citations.py` patches rows under bench lock and validates: any row with an outside/frontier value must cite URL+date+settings; rows without published frontier score are explicitly unmatched/not scored. Evidence `results/bench_frontier_citations.json` 4/4 true (85 live rows, 0 outside cells).
