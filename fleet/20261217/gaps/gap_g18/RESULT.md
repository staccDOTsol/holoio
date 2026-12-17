# gap_g18 — G18 Public site mirrored on Tor onion

## Item
- **ID:** G18 (`Goal`)
- **Title:** Public site mirrored on Tor onion `ngdvblcxyxatwwm453lijliu6kt5lekfieoil6qx6a45kakoncshczid.onion`
- **Proposed status:** **pass** (production onion live and verified over a fresh real Tor v3 circuit; minor content-drift caveats recorded below)

## Justification
The production onion address had not been probed in previous workers; only the locally generated dev-onion artifact existed. In this worker I started an isolated, fresh Tor client (own `DataDirectory`, own SOCKS port), waited for real `Bootstrapped 100%`, and probed the production onion live:

- Onion `http://ngdvblcxyxatwwm453lijliu6kt5lekfieoil6qx6a45kakoncshczid.onion/` → **HTTP 200**, 8,935 bytes, 5.193 s, `Server: SimpleHTTP/0.6 Python/3.12.3`, title `Holo`
- Both referenced assets on the onion returned **HTTP 200**:
  - `/assets/index-CtzpT1uq.js` (429,085 bytes)
  - `/assets/index-DwiKwUfM.css` (15,256 bytes, SHA-256 equal to clearnet)
- `/robots.txt` → 200 and byte-identical to clearnet
- All 11 summary checks: 8 true / 3 false (the 3 false are honest drift checks, not reachability failures)

The production Tor mirror is therefore live and serving the public site.

## Files added / changed
- **Added** `scripts/probe_tor_mirror.py` — reproducible production-onion probe: starts isolated Tor unless `--socks-port` given, waits for bootstrap, fetches onion + clearnet root/assets/robots/`/build`, writes JSON evidence with statuses, sizes, SHA-256, timings, headers and parity summary.
- **Added** `results/e2e/tor_production_onion_probe.json` — real live probe artifact (12,106 bytes).
- **Added** `tests/test_tor_mirror_probe.py` — 9 unit/evidence tests.
- **Added** `docs/TOR_MIRROR.md` — live probe table, verdict, and honest remaining drift.
- **Changed** `README.md` line 20 — replaced stale Tor onion address `inx57hht3cakte4ym427ob2d5zwswen72hjahjquthvymonzvgf6lzad.onion` with the production onion and linked the probe evidence/doc.

## Commands run
```bash
/root/holoio/.venv/bin/python scripts/probe_tor_mirror.py \
  --out results/e2e/tor_production_onion_probe.json
/root/holoio/.venv/bin/python -m unittest tests.test_tor_mirror_probe -v
/root/holoio/.venv/bin/python -m py_compile scripts/probe_tor_mirror.py tests/test_tor_mirror_probe.py
```

## Test counts
- `tests.test_tor_mirror_probe`: **9/9 passed** (6 helper/negative tests + 3 checks against the live evidence artifact)
- Probe summary: **11 checks, 8 true / 3 false**
  - True: onion root 200, clearnet root 200, onion all assets 200, onion robots 200, same title, robots bytes equal, common asset hash equal, clearnet SPA fallback
  - False (honest drift): root HTML bytes equal, same asset set, onion SPA fallback

## Exact evidence paths
- `results/e2e/tor_production_onion_probe.json` — live production onion evidence (fresh isolated Tor 0.4.9.11, `tor_mode=isolated_fresh_tor`, bootstrap `Bootstrapped 100% (done)")
- `docs/TOR_MIRROR.md` — summary table and limitations
- Pre-existing dev-onion artifacts kept separate: `results/e2e/tor_live_onion_http.json`, `results/e2e/tor_remote.json`

## Remaining gap / honest limitations
1. **Bundle drift:** the onion mirror serves the previous Vite bundle `index-CtzpT1uq.js` (429,085 bytes) while clearnet currently serves `index-Dup63SH2.js` (429,343 bytes). Root HTML differs only in the hashed JS filename; CSS is byte-identical. The onion needs a redeploy when the public site updates.
2. **SPA route fallback:** the onion is served by a static `python -m http.server`, so `/build` returns 404 on the onion while clearnet returns 200 with `index.html`. Root `/` and all assets resolve correctly.
3. Strict byte-for-byte parity between onion and clearnet is therefore not currently met; if the acceptance bar is byte parity rather than a live mirror, this item should be `partial` until the onion is redeployed with the current build and SPA fallback.

## Live vs local/sim
- **Live:** all probe fetches are real network requests through a fresh real Tor v3 circuit to the production onion, plus live `https://holoio.app` comparison.
- **Local:** the probe script, helper tests, docs and README edit are local repo artifacts; no deployment to the onion host was performed in this worker (`live_deployed=false` for changes made here; the existing production onion was observed live, not deployed by this worker).
