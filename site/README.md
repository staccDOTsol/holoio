# Holo site

Six-page site for HoloIO: Home, Run, Specialize, Receipt, Status, Bench.
Built with React, Vite, Tailwind, and shadcn-style Button, Badge, Card, and Separator components. Prerendered to static HTML for every route, with a Cloudflare Worker for the cached Bench and models proxy endpoints plus the live events stream.

## Commands

```bash
npm install
npm run dev        # Vite UI dev server at http://127.0.0.1:5173
npm run build      # type-check, client bundle, SSR bundle, prerender dist/
npm run preview    # static dist/ at http://127.0.0.1:4173 (API routes are not served here)
wrangler dev --ip 127.0.0.1 --port 8787   # full local Worker (dist/ + all /api/* routes)
npm run test:proxy # mock-upstream proxy test: routes, TTLs (5s/30s/1d), streaming events, absent-cache isolation
BASE_URL=http://127.0.0.1:8787 npm run uat
BASE_URL=https://holoio.app npm run uat   # adds live proxy, live cycle, browser-never-calls-RPC checks
npm run deploy     # build and deploy the Cloudflare Worker with static assets
```

UAT needs Google Chrome at `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome` (override with `CHROME_PATH`).
Screenshots and `uat-report.json` go to `/tmp/holo-uat` by default (override with `SHOT_DIR`).
`npm run test:proxy` runs `wrangler dev` on port 8797 against a local mock upstream and exercises 5s, 30s, running/finished cycle TTLs, SSE pass-through, canonical absent caching, and `/api/*` 404/405 behavior (takes about 35 seconds).

## Deploy

`wrangler.jsonc` deploys the `holoio` Worker (`worker/index.mjs`) with static assets from `dist/`, `run_worker_first` for `/api/*`, and the apex custom domain `holoio.app`.
`dist/<route>.html` and `dist/<route>/index.html` are generated for every route. The Bench page HTML starts at `Not yet`; after hydration it fetches `/api/bench` and renders the cached cycle.

## Proxy

All routes are GET only; the browser only fetches `/api/*` on `holoio.app` and never calls `rpc.holosol.xyz`.

| Route | Upstream | Cache-Control / TTL |
|---|---|---|
| `/api/bench` | `/holoio/v1/bench` | `public, max-age=5` |
| `/api/bench/events` | `/holoio/v1/bench/events` | streamed, `no-store` |
| `/api/bench/cycles` | `/holoio/v1/bench/cycles` | `public, max-age=5` |
| `/api/bench/cycles/:id` | same path | 5s while running, 1 day once finished |
| `/api/bench/cycles/:id/items` | same path (query forwarded) | 5s while running, 1 day once finished |
| `/api/bench/series` | `/holoio/v1/bench/series` (query forwarded) | `public, max-age=30` |
| `/api/bench/diff` | `/holoio/v1/bench/diff` | `public, max-age=30` |
| `/api/models` | `/v1/models` | `public, max-age=30` |

- Cache entries live in the Cloudflare Cache API under synthetic 200 responses with internal `x-holo-ttl`, `x-holo-absent`, and `x-holo-cycle-finished` headers; client responses rebuild the JSON body and exact `Cache-Control: public, max-age=<ttl>` header (no `stale-while-revalidate`, no Cloudflare 14400 rewrite). Cache keys include the query string.
- Upstream 404s, non-JSON bodies, and upstream errors (including the non-canonical 404 wares catalog) are never stored or rendered. They become canonical absent `{"error":"not found"}` with HTTP 404 and the route's normal cache TTL. Events absent responses are no-store.
- Items lifecycle: the Worker checks items payload lifecycle fields, cached cycle metadata, or the upstream cycle JSON to apply 5s while running vs 1 day once finished.
- `/api/bench/events` passes through only an upstream 200 `text/event-stream` response with `Cache-Control: no-store`. Anything else returns canonical absent JSON no-store, which makes the Bench page fall back to polling `/api/bench` every 5s.
- Other `/api/*` paths return canonical 404 JSON `no-store`; non-GET returns 405 `no-store`.

## Rules encoded in the build

- Primary filled action is only Run, on Home. Specialize is the ghost second door. Copy controls are quiet outline buttons.
- Nav is exactly Run, Specialize, Receipt, Status, Bench as text links; wraps on narrow phones without overflow.
- `holo run` is `Not shipped`; its copy button is disabled. Specialize has the browser jsonl form (Save jsonl, stays in browser) and the command block: `pip install holoio-swarm`, `cargo install holoio-swarm`, `holo expert add/status/pull`, plus the current SDK pipeline disclosure. Run does not claim `holo run` is shipped.
- The only receipt URL shown is `rpc.holosol.xyz/holoio/v1/run`. Run says other paths send a clock or an HMAC only the signer can check. No stub header is demoed as a receipt.
- Receipt lists seven fields: model hash, input hash, output hash, body hash, finalized slot, Ed25519 signature, `scheme hr1`; memo `4PQxcE…` read through two RPCs; errors return no receipt; Replay has `the swarm's run matched` with `320/320 mac`, `600/600 AMD`, `320/320 mac2 after one retry`; `Not this` includes a stub or a signer-only HMAC from any other URL.
- Home's muted block has one line: `A receipt is not a check.`
- Status has 12 rows: HoloIO-1 served `On. 5.25M. One URL. Exact.`; receipt on success `On. Not a check.`; key on Solana `On. Two witnesses.`; HoloIO-2 `On Hugging Face. Not served. Not exact.` with the held-out seed table on separate lines: `7007 394/436`, `8601 397/436, beside HoloIO-1 396/436, self-run`, `9109 390/436`, and no word `lead`; `/v1/models` is `holoio-1, canonical false.` from `/api/models` or `Not yet`; Bench is `cycle_id. status. <runner> <n>s, ... Self-run.` from `/api/bench` or `Not yet`; second verifier, audits, retrain, listing and paid traffic, and coin are `Not yet`; `aichat.fyi` is plain text, not a link. The muted line under the table is `a stale manifest slot returns 409. Memo 2XQFMZ7b… is a hash list, not a manifest.` Status never shows the bench score next to HoloIO-2.
- Bench order: digest, Runners, Diff, time control, Suites, then (after a suite opens) Items and its Series. Static SSR starts at `Not yet`; hydration reads `/api/bench`. Missing endpoints render their muted path (`/api/bench/events`, `/api/bench/diff`, `/api/bench/cycles`, `/api/bench/series`).
- Digest plain lines: `Cycle <id>. <Status>.` or `Running.`; `<suites_done> of <index_suites> suites. <items_scored> items scored.` (or `of <items_total>` when total is known); model, seed, box, and `USD <usd_so_far>` only when `usd_so_far` is set; `Self-run. Not a check.`; `<protocol_ok>/<protocol_n> on the protocol rows in summary.`; `Outside N. HoloIO only N. Harness pending N. Not matched yet N.` from server counts.
- Runners: one line per box with last item (blank when null, never invented), seconds since heartbeat badge (green fresh, amber when >600s), and last restart. Events stream updates counts and runners live; if `/api/bench/events` is not `text/event-stream`, the page polls `/api/bench` every 5s.
- Diff: two numeric columns; when seeds/models/settings differ a sentence sits above the table and the block is not a rung result. Null side is blank; delta cells are not coloured.
- Time control: `Now` plus earlier cycle ids (selected is full text colour, others muted), loaded from `/api/bench/cycles/:id`; when no earlier cycle exists it shows `No earlier cycle.`; when the endpoint is absent it shows the muted path `/api/bench/cycles`.
- Suite table puts richest scored rows (highest row cost, then items) on top; unscored rows keep payload order: Suite | Passed (passed/items and percent) | USD / item | Tokens in, out | Time p50, p95 | Other side. USD is blank when zero (`0.0` never printed). Time is blank unless `time_basis` is end-to-end at the caller over a public URL. Other side uses server `row.label` (HoloIO only, Harness pending, Not matched yet) or the cited score/source/date. Under a row: plain description (banned words omitted), harness with git sha only when 7–40 hex, shots, `overlap N` or `overlap unchecked`, `Partial`, `setting differs from source`, and `replay mismatches N` when >0. Suite names open all items; `failed items` opens pass=false items for that suite.
- Items sorted by `t_unix`: # (item `i`), t, pass, ms, usd, runner; no signature column. Opening an item shows its `sig` inline. Series follows items for the opened suite (`/api/bench/series?suite=...`), oldest first: Cycle | Seed | Passed | USD / item | Time p50 | Overlap.
- Never render `caveats`, `cost_basis`, a cairn hash/link, or HoloIO-2/seed 7007 on Bench. No chart, gradient, glow, emoji, or winner colour.
- No percent sign appears anywhere. The word `exact` appears only in Status `One URL. Exact.` and `Not exact.` Receipt uses `matched`. 394/436 on seed 7007 is the only status score. No seed 3003, `391/436`, gate-passed claims, gate 4 claims, public verifier claims, competitor or frontier line, Condor, PlayStation, RunPod, HoloIO-3, hfindex, fleets, Cherry, box names, Forever Magnet, router that picks, refusal test, benchmark wishlist, beat/win language, wares catalog, or RPC 404 body. Home carries no 5.25M or weights claim.
- Tokens, spacing scale, three type sizes, concentric radii, 44px tap targets, and transform/opacity-only motion are fixed in `tailwind.config.ts`, `src/index.css`, and the UI components.
- No external fonts, scripts, images, or links. No `curl`, emoji, gradients, glow, or glass.
