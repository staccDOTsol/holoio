# RESULT — w54_wholestack_rebake

Date: 2026-12-17. Worker: `w54_wholestack_rebake` (cwd
`/root/holoio-swarm/workers/w54_wholestack_rebake`).

Wholestack rebake of FE/desktop/web/CLI/MCP/plugin surfaces pointing at
`https://aichat.fyi` as-is including the Build canvas. Cloned
`https://github.com/staccDOTsol/openzoo` at HEAD
`c6092e906e452273cf30c1d75ca480d1fe3159cb` (2026-12-17). Downloaded release
artifacts/npm tarball, wrote the manifest/overlay/rebake scripts, built and
tested an independent standalone Electron shell `grokbot-desktop/`, and emitted
the final rebake report. No live deployment, site edit, paid inference call, or
paid Build POST was performed.

## Deliverables (all in cwd)

- `results/grokbot_releases.json` — full GitHub releases API metadata: 36
  releases, 284 assets.
- `results/wholestack_rebake_report.json` — final rebake report from
  `wholestack/rebake.sh` (counts, syntax, tests, live probes, artifacts,
  limitations).
- `docs/GROKBOT_HEAD_RELEASES.md` — HEAD/release inventory, all 36 releases,
  latest per-family asset names/sizes/digests, downloaded/not-downloaded notes.
- `docs/WHOLESTACK_REBAKE.md` — surface table, aichat Build/compute details,
  rebake usage, overlay mechanics, probe/test results, safety.
- `wholestack/manifest.json` — 12 surfaces with source repo/HEAD commit,
  package/version, `https://aichat.fyi` target (+ `/build`, `/api/build/run`,
  `/api/build/cairn`, compute good/rent), build command, honest status.
- `wholestack/overlay/aichat-surface.json` — aichat.fyi surface overlay.
- `wholestack/apply_overlay.py` — writes `grokbot-desktop/surface.json`; copies
  `openzoo-src` to `wholestack/out/openzoo`; patches copied `lib/config.js`
  default `apiBase` to `https://aichat.fyi`; adds `AICHAT_SURFACE.md`; writes
  `wholestack/out/overlay_report.json`. Does not modify `openzoo-src`.
- `wholestack/probe_surface.py` — read-only GET probes of aichat.fyi and
  openzoo.fun.
- `wholestack/emit_report.py` — composes the final report.
- `wholestack/rebake.sh` — refresh repo at HEAD, apply overlay, run syntax/tests,
  probe surface, emit report.
- `grokbot-desktop/` — standalone "Grok Bot Alt" Electron shell:
  `package.json` (mac dmg/zip, win nsis/portable, linux AppImage/deb),
  `main.js` (loads configured URL as-is, offline fallback on did-fail-load),
  `preload.js` (minimal contextBridge), `lib/shell-config.js`, `offline.html`,
  `surface.json`, `test/shell-config.test.js`. No interception/MITM/hijack.
- `artifacts/` — 26 files excluding `CHECKSUMS.sha256`, 331,363,905 bytes,
  SHA-256 in `artifacts/CHECKSUMS.sha256`.
- `openzoo-src/` — shallow clone at HEAD (with `node_modules` installed for
  tests).

## Key artifacts downloaded (verified)

- `artifacts/openzoo-0.51.32.tgz` — `npm pack openzoo@latest`; 701,232 bytes,
  sha256 `535e475e0a87076ff87a23706dcb5c6a0070518b18d2dc2338db55700e0cca4c`,
  104 files, `bin/openzoo.js`, version `0.51.32`.
- `artifacts/Grok_Bot_0.36.0_linux-x64.AppImage` — 131,628,000 bytes, sha256
  `59b6d8231e1aea7887feb4ce1a9b70129d24a35c0848c5d968fe4b05758f31b3`
  (matches GitHub digest).
- `artifacts/openzoo-bot-1.3.27-x86_64.AppImage` — 198,792,889 bytes, sha256
  `1d19fb27d00e4788cacb9975894eff3c4b716bd23ac84c4f353fd577055ded91`
  (matches GitHub digest).
- Launcher `launcher-v1.1.13` SHA256SUMS files (6), Omarchy Max latest small
  metadata files, release notes for 5 latest family releases, and live
  aichat.fyi snapshots (`index` 160,872 bytes, `llms.txt`, `openapi.json`,
  `x402.json`), plus npm registry latest JSON.
- Not downloaded: all other large binaries (launcher AppImage 266 MB > 250 MB
  cap; mac DMGs 273-450 MB; win EXEs; Omarchy rootfs 1.95 GB/DMG 1.42 GB);
  reasons recorded in `docs/GROKBOT_HEAD_RELEASES.md` and manifest.

## Commands run (representative)

```bash
git clone --depth 1 https://github.com/staccDOTsol/openzoo.git openzoo-src
curl -sS "https://api.github.com/repos/staccDOTsol/openzoo/releases?per_page=100" \
  -o results/grokbot_releases.json
curl -sS https://registry.npmjs.org/openzoo/latest -o artifacts/openzoo_registry_latest.json
/opt/node-v24.11.1-linux-x64/bin/npm view openzoo version dist-tags --json
/opt/node-v24.11.1-linux-x64/bin/npm pack openzoo@latest --pack-destination artifacts
curl -fL -o artifacts/<asset> <release asset URL>   # 2 large Linux AppImages
sha256sum artifacts/* | sort -k2 > artifacts/CHECKSUMS.sha256
/opt/node-v24.11.1-linux-x64/bin/node --check <29 files>
(cd grokbot-desktop && npm install --no-audit --no-fund)
(cd grokbot-desktop && npm test)
(cd openzoo-src && npm install --no-audit --no-fund)
(cd openzoo-src && node --test launcher/test.cjs launcher/chat-visibility.test.cjs launcher/lifecycle.test.cjs)
(cd openzoo-src && node --test test/grokbot-*.test.js test/grokui*.test.js ...)
(cd openzoo-src && npm test)
./wholestack/rebake.sh
```

## Counts / results

- openzoo HEAD: `c6092e906e452273cf30c1d75ca480d1fe3159cb`; HEAD package version
  `0.51.29` (lock root `0.51.23`); npm latest `0.51.32`. npm tarball has
  `lib/aichat-proxy.js` and `lib/holos-rpc.js` absent at HEAD.
- GitHub releases: 36, assets 284. Latest per family: `grokbot-v0.36.0`,
  `openzoo-bot-v1.3.27`, `launcher-v1.1.13`, `omarchymax-win-v0.1.5`,
  `omarchymax-mac-v0.1.13`. **No `grokui-v*` tag/release.** Separate repos
  `grokui`, `grokbot`, `aichat`, `aichat-fyi`, `openzoo-site` return 404.
- Manifest surfaces: 12 across kinds `web`, `desktop-electron` (4), `website`,
  `cli`, `mcp-server`, `sdk-compat`, `browser-extension`, `sdk-adapter`,
  `plugin-patch`.
- Syntax checks: **29/29 pass** `node --check`.
- Tests:
  - `grokbot-desktop`: **8/8 pass**; `npm install --no-audit --no-fund`
    succeeded (405 packages, ~6s).
  - openzoo launcher: **12/12 pass**.
  - openzoo focused grokui/grokbot: **63/63 pass**.
  - openzoo full `npm test`: **not green** — latest rebake run 391 tests,
    379 pass, 11 fail, 1 skipped (earlier manual run 409 tests, 398 pass,
    10 fail, 1 skipped). Failures include missing `Grok Bot.app` asar,
    `fetch.test.js`/`models.test.js` network-dependent files, and funding/onramp
    assertion drift. Logs in `wholestack/out/logs/`.
- Read-only live probes: 9 URLs — 6 HTTP 200 (`/`, `/build`, `/llms.txt`,
  `/pricing`, `/v1/models`, `/openapi.json`), 2 HTTP 404 (GET
  `/api/build/run`, GET `/api/build/cairn`), 1 HTTP 402 with
  `x-vercel-error: DEPLOYMENT_DISABLED` (`https://openzoo.fun/`), 0 network
  errors.
- Overlay: applied to copy only; 1 patch
  (`wholestack/out/openzoo/lib/config.js` `apiBase` default
  `https://x402-tokens.fly.dev` -> `https://aichat.fyi`), plus
  `AICHAT_SURFACE.md` and `grokbot-desktop/surface.json`; `openzoo-src` stays
  git-clean.
- Build canvas: `/build` GET 200 same SPA; POST `/api/build/run` / cairn not
  executed; duration multipliers `run x3, hour x3, day x72, week x504,
  month x2160`; `compute_good_rent.verified=false` (no public rate card and no
  paid POST; `compute_offer {provider, price_usd, duration}` never observed live).
- Rebake report `overall_status`: `completed_with_honest_gaps`.

## Honest limitations

- No live deployment, DNS, site edit, paid inference, or Build POST was made;
  aichat.fyi and openzoo.fun status is read-only GET observation only.
- Compute good/rent economics are unverified (`false`), not computed from live
  provider quotes.
- `aichat.fyi` has no public source repo found; it is treated as a live as-is
  surface and snapshotted.
- npm `0.51.32` is ahead of GitHub HEAD `0.51.29`; both are recorded, and only
  the copied overlay tree was patched, never upstream `openzoo-src`.
- No `grokui-v*` release exists; `grokui-app` installer was not built.
  `openzoo-bot` and `launcher` installers were not rebuilt (only git source,
  tests, release metadata, and two downloaded AppImages verified).
- Full upstream openzoo `npm test` has environmental/network/assertion failures
  (recorded above, not hidden). `paperclip-adapter` deps were not installed;
  `extension` and `openzoo-mcp-server` were not exercised end-to-end; MCP
  handshake was not run against live `aichat.fyi/mcp`.
- `claude-app-patch` is incomplete at HEAD (`app` directory absent).
- `openzoo.fun` is currently disabled (`DEPLOYMENT_DISABLED`); cafe/shared-room
  website source is not in the repo (handoff docs only).
- Safety: upstream openzoo contains vendor-app hijack/MITM paths (`openzoo bot`
  / hosts / TLS takeover); these were **not** reused or documented as a recipe.
  `grokbot-desktop/` is a standalone alternative UI only.
