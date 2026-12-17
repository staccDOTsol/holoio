# Holo site

Six-page site for HoloIO: Home, Run, Specialize, Receipt, Status, Bench.
Built with React, Vite, Tailwind, and shadcn-style Button, Badge, Card, and Separator components. Prerendered to static HTML for every route, with a Cloudflare Worker for the two cached proxy endpoints.

## Commands

```bash
npm install
npm run dev        # Vite UI dev server at http://127.0.0.1:5173
npm run build      # type-check, client bundle, SSR bundle, prerender dist/
npm run preview    # static dist/ at http://127.0.0.1:4173 (API routes are not served here)
wrangler dev --ip 127.0.0.1 --port 8787   # full local Worker (dist/ + /api/bench + /api/models)
npm run test:proxy # mock-upstream proxy test: schema/schema-negative validation, 30s cache, 404 wares isolation
BASE_URL=http://127.0.0.1:8787 npm run uat
BASE_URL=https://holoio.app npm run uat   # adds live proxy, live cycle, browser-never-calls-RPC checks
npm run deploy     # build and deploy the Cloudflare Worker with static assets
```

UAT needs Google Chrome at `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome` (override with `CHROME_PATH`).
Screenshots and `uat-report.json` go to `/tmp/holo-uat` by default (override with `SHOT_DIR`).
`npm run test:proxy` runs `wrangler dev` on port 8797 against a local mock upstream and waits 31 seconds once to prove the 30-second cache expiry.

## Deploy

`wrangler.jsonc` deploys the `holoio` Worker (`worker/index.mjs`) with static assets from `dist/`, `run_worker_first` for `/api/*`, and the apex custom domain `holoio.app`.
`dist/<route>.html` and `dist/<route>/index.html` are generated for every route. The Bench page HTML starts at `Not yet`; after hydration it fetches `/api/bench` and renders the cached cycle.

## Proxy

- `GET /api/bench` → `GET https://rpc.holosol.xyz/holoio/v1/bench`
- `GET /api/models` → `GET https://rpc.holosol.xyz/v1/models`
- Both return `Cache-Control: public, max-age=30`, one Cache API entry per path, no `stale-while-revalidate`. Cache hits rebuild the response so the header stays 30 seconds.
- Bench passes through only a JSON object with `schema === "holoio/bench_cycle/1"` and `rows` as an object. Anything else — including the old array shape, a wrong schema, or a 404 wares catalog — is stored as `{}` for 30 seconds.
- Models passes through only a 200 JSON object with a `data` array. Anything else — including a 404 wares catalog — is stored as `{ "data": [] }` for 30 seconds.
- Other `/api/*` paths return 404 `no-store`; non-GET returns 405 `no-store`. Receipt checks and `holo run` are not proxied.
- The browser only fetches `/api/bench` and `/api/models`; it never calls `rpc.holosol.xyz`. Bench and Status read those endpoints on load.

## Rules encoded in the build

- Primary filled action is only Run, on Home. Specialize is the ghost second door. Copy controls are quiet outline buttons.
- Nav is exactly Run, Specialize, Receipt, Status, Bench as text links; wraps on narrow phones without overflow.
- `holo run` is `Not shipped`; its copy button is disabled. Specialize commands copy real CLI strings.
- The only receipt URL shown is `rpc.holosol.xyz/holoio/v1/run`. Run says other paths send a clock or an HMAC only the signer can check. No stub header is demoed as a receipt.
- Receipt lists seven fields: model hash, input hash, output hash, body hash, finalized slot, Ed25519 signature, `scheme hr1`; memo `4PQxcE…` read through two RPCs; errors return no receipt; Replay has `the swarm's run matched` with `320/320 mac`, `600/600 AMD`, `320/320 mac2 after one retry`; `Not this` includes a stub or a signer-only HMAC from any other URL.
- Home's muted block has one line: `A receipt is not a check.`
- Status has 12 rows: HoloIO-1 served `On. 5.25M. One URL. Exact.`; receipt on success `On. Not a check.`; key on Solana `On. Two witnesses.`; HoloIO-2 `On Hugging Face. Not served. Not exact. 394/436 on seed 7007.`; `/v1/models` is `holoio-1, canonical false.` from `/api/models` or `Not yet`; Bench is `cycle_id. Self-run.` from `/api/bench` or `Not yet`; second verifier, audits, retrain, listing and paid traffic, and coin are `Not yet`; `aichat.fyi` is plain text, not a link. The muted line under the table is `a stale manifest slot returns 409. Memo 2XQFMZ7b… is a hash list, not a manifest.` Status never shows the bench score next to HoloIO-2.
- Bench shows `Not yet` only when `/api/bench` is not a `holoio/bench_cycle/1` object with rows object. A cycle renders header lines `cycle_id`, `model`, `seed <n>`, `Self-run. Not a check.`, `<protocol_ok>/<protocol_n>`, then one table with columns Suite, Passed, USD / item, Tokens in, out, Time p50, p95, Other side. Rows render in upstream order (a `0/40` row is not sorted down). Passed is `passed/items`; the 13-gram overlap count sits beside the passed score when the row has one. USD is blank when zero; `0.0` is never printed. Time is blank unless the row explicitly says the clock was the caller, over the public URL, end to end; compute-only milliseconds are blank. Other side is the cited value or `Unmatched`. Muted under the row: harness name, a commit only if it is a 7–40 hex git sha, and `Partial` when `partial` is true. No caveat paragraph, no box name, no upstream notes, no caveats, no winner color, no badges, no beat/win/frontier wording.
- No percent sign appears anywhere. The word `exact` appears only in Status `One URL. Exact.` and `Not exact.` Receipt uses `matched`. 394/436 on seed 7007 is the only status score. No seed 3003, `391/436`, gate-passed claims, gate 4 claims, public verifier claims, competitor or frontier line, Condor, PlayStation, RunPod, HoloIO-3, hfindex, fleets, Cherry, box names, Forever Magnet, router that picks, refusal test, benchmark wishlist, beat/win language, wares catalog, or RPC 404 body. Home carries no 5.25M or weights claim.
- Tokens, spacing scale, three type sizes, concentric radii, 44px tap targets, and transform/opacity-only motion are fixed in `tailwind.config.ts`, `src/index.css`, and the UI components.
- No external fonts, scripts, images, or links. No `curl`, emoji, gradients, glow, or glass.
