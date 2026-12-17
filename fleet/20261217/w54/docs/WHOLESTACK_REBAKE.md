# Wholestack Rebake (w54)

Date: 2026-12-17. Target surface: **`https://aichat.fyi` as-is**, including the
HoloIO Build canvas (`/build`, POST `/api/build/run`, POST `/api/build/cairn`).
Repo under test: `https://github.com/staccDOTsol/openzoo` @
`c6092e906e452273cf30c1d75ca480d1fe3159cb` (2026-12-17), cloned into
`openzoo-src/`.

No live deployment, DNS change, site edit, paid inference call, or paid Build
POST was performed. All live checks were read-only GETs.

## Deliverables

| Path | What |
|---|---|
| `wholestack/manifest.json` | 12-surface wholestack manifest (source repo/HEAD, version, aichat target + Build routes, build commands, honest statuses, release/artifact inventory, limitations) |
| `wholestack/overlay/aichat-surface.json` | Canonical aichat.fyi surface overlay (default URL, routes, docs, build canvas, safety) |
| `wholestack/apply_overlay.py` | Writes `grokbot-desktop/surface.json`; copies `openzoo-src` -> `wholestack/out/openzoo`; patches copied default `apiBase` to `https://aichat.fyi`; adds `AICHAT_SURFACE.md`; writes `wholestack/out/overlay_report.json`. Never edits `openzoo-src`. |
| `wholestack/probe_surface.py` | Read-only GET probes of aichat.fyi + openzoo.fun; writes `wholestack/out/surface_probe.json` |
| `wholestack/emit_report.py` | Builds `results/wholestack_rebake_report.json` from step outputs |
| `wholestack/rebake.sh` | Refreshes repo at HEAD, applies overlay, runs syntax/tests, probes surface, emits final report |
| `grokbot-desktop/` | Standalone "Grok Bot Alt" Electron shell loading `https://aichat.fyi` as-is (main, preload, offline fallback, electron-builder mac/win/linux targets, 8 tests) |
| `artifacts/` | Downloaded release assets/tarball/snapshots + `CHECKSUMS.sha256` (26 files, 331,363,905 bytes) |
| `results/grokbot_releases.json` | Full GitHub releases API metadata (36 releases, 284 assets) |
| `results/wholestack_rebake_report.json` | Final rebake report (counts, syntax, tests, probes, artifacts, limitations) |
| `docs/GROKBOT_HEAD_RELEASES.md` | HEAD/release inventory, all releases, latest family assets, downloaded/not-downloaded |

## Run the rebake

```bash
cd /root/holoio-swarm/workers/w54_wholestack_rebake
./wholestack/rebake.sh
```

It uses `/opt/node-v24.11.1-linux-x64/bin/node`, `/opt/node-v24.11.1-linux-x64/bin/npm`
(or `node`/`npm` fallback) and `/root/holoio/.venv/bin/python` (or `python3`). If
GitHub is unreachable it keeps the existing clone and records
`offline_kept_existing_head`; the read-only aichat probe records errors instead
of failing. Optional env: `RUN_OPENZOO_TESTS=0`, `RUN_OPENZOO_FULL_TESTS=0`.

## Surfaces (12)

| id | kind | source / version | aichat target | honest status |
|---|---|---|---|---|
| `aichat-web` | web | live as-is, no public source repo found; snapshot `x-aichat-ui: v2` | `/`, `/build`, `/api/build/run`, `/api/build/cairn` | **live_as_is** — GET `/` and `/build` 200, `/v1/models` 200; GET build APIs 404; Build POSTs not called |
| `grokui-alt-ui` | desktop-electron | openzoo HEAD `grokui-app/` + `lib/grokui.mjs`; `openzoo-grokui@1.5.97` | aichat + build paths | source syntax OK, 63 focused tests pass; no `grokui-v*` release; upstream serves localhost sidecar, not aichat; installer not built |
| `grokbot-desktop-alt` | desktop-electron | new `grokbot-desktop/` `0.1.0` | aichat + build paths | implemented + tested 8/8, syntax OK, `npm install` OK (405 pkgs, ~6s); electron-builder config mac dmg/zip, win nsis/portable, linux AppImage/deb; installers not built |
| `openzoo-bot-desktop` | desktop-electron | openzoo HEAD `grokbot-app/` `openzoo-bot@1.0.0`; release `openzoo-bot-v1.3.27` | aichat + build paths | AppImage downloaded & sha256 verified; upstream wrapper hijack paths excluded from rebake for safety; not rebuilt |
| `openzoo-cafe-shared-room` | website | openzoo HEAD `lib/grokbotweb.js`, `grokbotAccount.js`, grokroom bridge, site handoff docs | aichat + build paths | source syntax OK; `openzoo.fun` live HTTP 402 `DEPLOYMENT_DISABLED`; site source not in repo; no live cafe deployed |
| `openzoo-launcher` | desktop-electron | openzoo HEAD `launcher/` `openzoo-launcher@1.1.0`; latest release `launcher-v1.1.13` | aichat + build paths | launcher tests 12/12 pass; release checksums downloaded; HEAD version lags release; installers not downloaded/rebuilt |
| `openzoo-cli` | cli | openzoo HEAD `bin/openzoo.js` `0.51.29`; npm `0.51.32` tarball downloaded/inspected | aichat + build paths + `/v1/*` | syntax OK; npm tarball 104 files, 701,232 bytes, sha256 verified; overlay copy default `apiBase` patched to aichat.fyi; no paid live call |
| `openzoo-mcp-server` | mcp-server | openzoo HEAD `lib/mcp.js`, `mcphttp.js`, `mcpbridge.js` | aichat `/mcp` + build paths | syntax OK; aichat `/llms.txt`/OpenAPI document POST `/mcp` Streamable HTTP; no live MCP handshake run |
| `openzoo-sdk-compat` | sdk-compat | openzoo README/proxy; OpenAI/Anthropic/OpenRouter compat | `/v1/models`, `/v1/chat/completions`, `/openrouter/v1/models`, build paths | documented; `/v1/models` live 200; no standalone SDK package in repo; no SDK call made |
| `openzoo-voice-extension` | browser-extension | openzoo HEAD `extension/` `0.2.0` | aichat + build paths | source present; not loaded/tested; still targets localhost shim |
| `openzoo-paperclip-adapter` | sdk-adapter | openzoo HEAD `paperclip-adapter/` `0.1.6` | aichat + build paths | syntax OK; deps not installed, not installed into Paperclip |
| `openzoo-claude-app-patch` | plugin-patch | openzoo HEAD `claude-app-patch/build.sh` only | aichat + build paths | incomplete: `claude-app-patch/app` absent at HEAD; macOS-only script, not buildable here |

## aichat.fyi Build canvas + compute good/rent

Captured from `artifacts/aichat_fyi_index_snapshot_20261217.html` (sha256
`92fe44145b815b91c31034348f4c77272d5c4d5702bde3c1a7eb77770073b362`):

- `https://aichat.fyi/build` returns the same SPA HTML (200, 160,872 bytes).
- POST `/api/build/run` payload fields from client: `prompt`, `html`, `title`,
  `duration`, `build_id`. Response fields consumed: `ok`, `build_id`, `html`,
  `title`, `charged_credits`, `charge.base_curve_credits`,
  `charge.duration_multiplier`, `compute_offer {provider, price_usd, duration}`.
- POST `/api/build/cairn` payload: `build_id`, `title`, `html`, `visibility`,
  `action`, `e2e`, `use_cairn`; response: `ok`, `cairn_used`, `cairn_hash`,
  `cairn_error`.
- Duration multipliers in the UI: `run` x3, `hour` x3, `day` x72, `week` x504,
  `month` x2160.
- GET probes: `/api/build/run` -> HTTP 404, `/api/build/cairn` -> HTTP 404.
  The OpenAPI snapshot (`artifacts/aichat_fyi_openapi_snapshot_20261217.json`,
  29 paths) documents no `/build` paths.
- **compute good/rent:** `verified=false`. No public compute rate card was found
  and no paid POST was executed, so `compute_offer` was never observed live and
  good/rent economics are **not** computed or claimed.

## Live read-only probe results (final rebake run)

| URL | Status | Notes |
|---|---:|---|
| `https://aichat.fyi/` | 200 | 160,872 bytes, `x-aichat-ui: v2` |
| `https://aichat.fyi/build` | 200 | same SPA HTML |
| `https://aichat.fyi/llms.txt` | 200 | 4,580 bytes |
| `https://aichat.fyi/pricing` | 200 | 14,572 bytes |
| `https://aichat.fyi/v1/models` | 200 | 124,710 bytes |
| `https://aichat.fyi/openapi.json` | 200 | 13,064 bytes |
| `https://aichat.fyi/api/build/run` | 404 | GET only; POST not run |
| `https://aichat.fyi/api/build/cairn` | 404 | GET only; POST not run |
| `https://openzoo.fun/` | 402 | `x-vercel-error: DEPLOYMENT_DISABLED` |

## HEAD / release / package discrepancies (honest)

- GitHub HEAD `package.json` = `0.51.29` (lock root `0.51.23`), npm latest =
  `0.51.32`. The npm tarball includes `lib/aichat-proxy.js` and
  `lib/holos-rpc.js` absent at HEAD.
- Releases are 2026-09-03..11 (predate HEAD 2026-12-17). No `grokui-v*` release
  or tag exists. `openzoo-bot` HEAD version `1.0.0` vs release `1.3.27`;
  `launcher` HEAD `1.1.0` vs release `1.1.13`.
- `staccDOTsol/grokui`, `grokbot`, `aichat`, `aichat-fyi`, `openzoo-site` are 404;
  only `staccDOTsol/openzoo` exists.

## Tests and checks (final rebake run)

- Syntax: 29/29 files pass `node --check` (openzoo key JS/MJS/CJS + extension +
  paperclip + grokbot-desktop).
- `grokbot-desktop`: `npm test` 8/8 pass; `npm install --no-audit --no-fund`
  succeeded (405 packages, ~6s; node_modules ~566 MB).
- `openzoo` launcher tests: 12/12 pass.
- `openzoo` focused grokui/grokbot tests: 63/63 pass.
- `openzoo` full `npm test`: **not green / environment-dependent** — latest run
  391 tests, 379 pass, 11 fail, 1 skipped (earlier manual run: 409 tests,
  398 pass, 10 fail, 1 skipped). Failures include missing `Grok Bot.app` asar,
  `fetch.test.js` / `models.test.js` network-dependent files, and funding/onramp
  assertion drift. Per-suite logs are in `wholestack/out/logs/` and summarized
  in `results/wholestack_rebake_report.json`.
- Artifacts: 26 files, 331,363,905 bytes; 2 large Linux AppImages <250 MB,
  SHA-256 matches GitHub digests; checksums in `artifacts/CHECKSUMS.sha256`.

## Overlay mechanics

`wholestack/apply_overlay.py` writes `grokbot-desktop/surface.json` from the
overlay and copies `openzoo-src` (excluding `.git`, `node_modules`, `dist`) to
`wholestack/out/openzoo`, changing exactly one occurrence in the copied
`lib/config.js`:

```
apiBase: (process.env.OPENZOO_API_BASE || 'https://aichat.fyi')
```

It also writes `wholestack/out/openzoo/AICHAT_SURFACE.md` with routes/docs.
The upstream clone `openzoo-src` stays clean (`git status` empty). Payment/x402
compatibility of the upstream openzoo payer against aichat.fyi was **not**
live-tested (no paid calls), so the overlay is a default-URL + docs surface
change only, not a claim of working payments.

## Safety

- No traffic interception, MITM, `/etc/hosts` hijack, TLS override or official
  Grok Bot/xAI takeover recipe is included or recommended.
- `grokbot-desktop/` is a standalone alternative UI that loads
  `https://aichat.fyi` as-is with an offline fallback and minimal preload bridge.
- The upstream `openzoo-bot` wrapper's hijack code paths are documented in the
  manifest as excluded from the rebake, not reused.
- Tests are real commands run here; no results were fabricated. Live Build
  POSTs and paid inference calls were deliberately not executed.
