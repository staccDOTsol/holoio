# Grok Bot Native UI for aichat.fyi

This worker (`w55_grokbot_native_ui`) delivers `grokbot-native/`, a standalone Electron desktop client that reimplements every aichat.fyi feature in its own native UI against the live APIs. It echoes the dark Grok Bot chat look from `staccDOTsol/openzoo` HEAD (`grokui-app/`, `grokbot-app/`, `lib/grokui.mjs`) and reuses the openzoo MIT app icons.

Standalone replacement only:

- No interception, MITM, proxy hijack or patch of official xAI or Cursor Grok Bot.
- Never reads or writes `~/.grokbot`, never touches `/Applications`, never launches a vendor app.
- No official xAI or Cursor code, endpoints or branding are used. The window brand is `Holo Bot`, backed by the public aichat.fyi and rpc.holosol.xyz APIs.

## Files

```
grokbot-native/
  app/
    index.html        four native views, sidebar, header pills, status strip
    styles.css        dark Grok Bot aesthetic, responsive 900x640 and up
    app.js            vanilla ES module UI logic, no build step
    core.mjs          shared URL builders, SSE parser, share links, cairn logic, health checks
  main.js             Electron main process, local static server child, menu, IPC, guards
  preload.js          contextBridge copyText and openExternal only
  server.mjs          local static dev server (127.0.0.1, ephemeral or fixed port)
  package.json        electron + electron-builder targets (dmg, nsis, AppImage)
  build/              icon.icns, icon.ico, icon.png (reused from openzoo MIT), entitlements.mac.plist
  tests/
    core.test.mjs     unit tests for API client, share links, compute query, cairn, SSE, receipts
    server.test.mjs   static server, package targets, node --check, dash and no-interception checks
    live_probe.mjs    live API probes + syntax checks + unit test run, writes results JSON
```

The repo clone `openzoo/` is kept in the worker cwd for reference only and is not part of the app.

## Feature mapping: aichat.fyi to Grok Bot native view

| aichat.fyi feature | Live API | Native view | Behavior |
|---|---|---|---|
| Prepaid key connect | `X-Holosol-Session` on chat and build calls | Chat key bar + Status key card + header key pill | Stored in localStorage under `grokbot_native_key_v1`, never rendered back, sent only as the header. Disconnect clears it. |
| Model picker | `GET https://aichat.fyi/v1/models` | Chat pill input bar model select | Loads all available models (159 at probe time), self-run and chat first, keeps selection in localStorage. Error state shown if the list fails. |
| Chat | `POST https://aichat.fyi/v1/chat/completions` | Chat transcript with `#57575c` user pills and `#262626` assistant pills | Streams SSE when supported, parses delta content, falls back to JSON when the response is JSON or a stream is rejected. Retries once as non-stream on stream rejection. |
| Conversation persistence | none (local) | Sidebar conversation list | Conversations, active id, selected model and titles persist in localStorage under `grokbot_native_ui_v1`. New, switch, search and delete work. |
| Per-message receipt info | Response headers `X-Holo-Receipt`, `X-Holosol-Credits-Charged`, `X-Holosol-Credits-Remaining`, `X-Holoio-Price-Mode`, `X-Holosol-Price-Micro-Usd` | Expandable receipt line under assistant bubble | Only present headers are shown. `hr1` payload is base64url decoded for slot, kind, verification, payment and model hash. No numbers are invented. |
| Live credits and pricing pill | `GET https://rpc.holosol.xyz/holoio/v1/pricing` | Header pricing pill + credits pill + sidebar status strip + Status pricing card | Shows `mode` (live `scoped_bonding_curve`), selected model `credits_equiv` and `effective_price_micro_usd`, or the documented fallback quote if the model is absent. Credits pill uses only response credit headers. |
| Build run compute | `POST https://aichat.fyi/api/build/run` with key header | Build canvas primary CTA `Generate build` | Sends prompt, html, title, duration (`run`, `hour`, `day`, `week`, `month`) and `build_id`. Displays charged credits, base curve credits and multiplier, price mode, compute offer and isolation badge only from response body and headers. 402 shows the live `build_compute_requires_prepaid_key` error. |
| Sandboxed preview and E2E | none (client) | Build canvas editor + iframe | Iframe uses `sandbox="allow-scripts allow-forms allow-popups"`. `withE2EHarness` injects a postMessage script that reports title, non-empty body, interactive control count and page errors. Parent checks `ev.source === preview.contentWindow` and applies a 2600 ms timeout. |
| Share Private / Share Public / Deploy | Only optional `POST /api/build/cairn` | Build canvas share row | Always builds `https://aichat.fyi/build#b=<base64url>&v=private|public[&deploy=1][&cairn=<hash>]`. Private shares never post a cairn and never include a cairn param. Public shares attach a cairn when the checkbox is on and append `&cairn=` only when the API returns a hash. Any cairn failure is reported as optional while the link still works. |
| Attach cairn optional | `POST https://aichat.fyi/api/build/cairn` | Build canvas checkbox (default on for public) | Private or unchecked skips the network call and returns the same `cairn_optional_off` or `private_not_published_optional_cairn` outcome. Mocked tests cover hash success, HTTP failure and network failure. |
| Load shared build | URL `#b=` fragment | Build canvas `Load shared` row + hashchange listener | Parses full link or raw fragment, validates base64url JSON and string html, loads title/html/e2e, switches to Build and shows visibility, deploy and cairn state. |
| What is good compute | `GET https://rpc.holosol.xyz/holoio/v1/compute/good` | Compute view query card + results | Duration selector, capability chips (`build`, `sandbox`, `gpu`, `container`, `preview`), numeric inputs (`min_vram_gb`, `min_ram_gb`, `min_cpu_cores`, `max_usd`). Renders ranked offer cards with provider, capabilities, resources, price, x402 accepts and rejected reasons. |
| Compute rent | `POST https://rpc.holosol.xyz/holoio/v1/compute/rent` | Rent button per offer and selected quote | Shows 402 x402 accepts quote with network, scheme, asset, amount and payTo, plus prepaid alternative; shows 503 `no_compute_offer_matches_capability_resources` with rejected reasons. |
| Run selected build on prepaid credits | `POST https://aichat.fyi/api/build/run` | Compute `Run selected build on prepaid credits` button | Switches to Build with the selected duration, shows the selected offer price and prepaid endpoint, and focuses the prompt for the Generate build call. |
| Settings and status strip | `GET /build`, `GET /health`, pricing, compute good | Sidebar dock status strip + Status view | Lists all endpoint URLs, key connected state, external links to aichat.fyi and /build, live pricing details and four pass/fail health check dots with details. Health checks run on load and on `Run health checks`. |

## Aesthetic

- Black background `#000000`, panels `#0b0b0d` and `#131315`, surfaces `#1c1c1e`, pill bar `#2c2c2e`.
- User bubble `#57575c`, assistant bubble `#262626`, text `#ececec`, muted `#8e8e93`.
- Circular bot avatar, header avatar and conversation list like Grok Bot.
- Pill composer with model select, message input and round white send button.
- Lime accent `#b8f240` for primary CTA, active nav, pass dots and prices.
- Two column build editor and preview on wide windows, stacked under 1040 px; window min size 900x640.
- No em or en dashes in UI copy, source or docs.

## Run and test

From `grokbot-native/`:

```
npm install
npm start                 # Electron desktop app
npm run dev               # local static dev server at http://127.0.0.1:4173/app/index.html
npm test                  # node --test tests/*.test.mjs (36 tests)
npm run check             # node --check on every JS file
npm run probe             # live API probes + syntax checks + unit tests, writes ../results/grokbot_native_ui.json
```

Without npm install, the app source can be exercised directly in a browser through `node server.mjs`.

## Desktop packaging

`electron-builder` is configured in `package.json`:

```
npm run dist:mac          # dmg, arm64 and x64
npm run dist:win          # nsis, arm64 and x64
npm run dist:linux        # AppImage, arm64 and x64
npm run dist:all          # all platforms
```

Artifacts name pattern is `${name}-${version}-${arch}.${ext}`. macOS uses hardened runtime and `build/entitlements.mac.plist`. The `asar` setting is false so `main.js` can spawn `server.mjs` with the packaged Electron binary in `ELECTRON_RUN_AS_NODE=1` mode, the same scaffolding pattern as openzoo `grokui-app`.

## Verified

- `node --check` passed on 8 JavaScript files: `main.js`, `preload.js`, `server.mjs`, `app/core.mjs`, `app/app.js`, `tests/core.test.mjs`, `tests/server.test.mjs`, `tests/live_probe.mjs`.
- Unit tests: 36 passed, 0 failed (see `results/grokbot_native_ui.json` `unit_tests`).
- Static server tests: root redirect, `/app/index.html`, `app.js`, `core.mjs`, `styles.css`, `/healthz`, traversal block, 404, 405 and HEAD.
- Source checks: package targets for dmg arm64/x64, nsis arm64/x64, AppImage arm64/x64; no em or en dashes; no `.grokbot`, `/Applications`, MITM or interception references.
- Live probes: 11 of 11 true, including `/build` 200 with `buildDropdownBtn`, `/v1/models` 159 models, pricing mode `scoped_bonding_curve`, compute good default day (1 offer, selected `holoio-local/holoio-build-isolate` at $1.2/day), compute good GPU filter rejection reasons, compute good `build,preview` match, compute rent week build 402 with 2 x402 accepts, compute rent month GPU 503 no match, build run no key 402, build cairn `use_cairn: false` ok true with `cairn_optional_off`, and rpc `/health` 200.

## Not verified (honest limits)

- Electron was not launched headless here; no GUI session or Electron binary was installed. Renderer behavior is validated by unit tests, static server tests, source checks and live API probes, not by an Electron window run.
- No paid chat or `/api/build/run` E2E was run because no prepaid Holosol key was provided. The 402 gates are live verified; charge headers, streaming chat with a real key and paid build billing were not exercised.
- `electron-builder` installers (dmg, exe, AppImage) were not produced in this environment; only the target configuration is checked statically.
- No browser screenshot or pixel comparison was captured. The Grok Bot look is verified from CSS color tokens and DOM structure.
- Public cairn publish with `use_cairn: true` was not repeated live to avoid posting test cairns; only `use_cairn: false` was probed live and `use_cairn: true` is covered with mocked fetch.
- Live compute offer inventory can change; absence of GPU or container offers at probe time is reported as rejected reasons, not as a product failure.
