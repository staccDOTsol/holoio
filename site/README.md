# Holo site

Static, five-page site for HoloIO: Home, Run, Specialize, Receipt, Status.
Built with React, Vite, Tailwind, and shadcn-style Button, Badge, Card, and Separator components. Prerendered to static HTML for every route.

## Commands

```bash
npm install
npm run dev        # local preview at http://127.0.0.1:5173
npm run build      # type-check, client bundle, SSR bundle, prerender dist/
npm run preview    # serve dist/ at http://127.0.0.1:4173
npm run uat        # Playwright + axe UAT against http://127.0.0.1:4173
BASE_URL=https://holoio.app npm run uat   # same UAT against production
npm run deploy     # build and deploy the Cloudflare Worker with static assets
```

UAT needs Google Chrome at `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome` (override with `CHROME_PATH`).
Screenshots and `uat-report.json` go to `/tmp/holo-uat` by default (override with `SHOT_DIR`).

## Deploy

`wrangler.jsonc` deploys the `holoio` Worker with static assets from `dist/` and the apex custom domain `holoio.app`.
`dist/<route>.html` and `dist/<route>/index.html` are generated for every route.

## Rules encoded in the build

- Primary filled action is only Run, on Home. Specialize is the ghost second door. Copy controls are quiet outline buttons.
- `holo run` is `Not shipped`; its copy button is disabled. Specialize commands copy real CLI strings.
- The only receipt URL shown is `rpc.holosol.xyz/holoio/v1/run`. Run says other paths send a clock or an HMAC only the signer can check. No stub header is demoed as a receipt.
- Receipt lists seven fields: model hash, input hash, output hash, body hash, finalized slot, Ed25519 signature, `scheme hr1`; memo `4PQxcE…` read through two RPCs; errors return no receipt; Replay has `the swarm's run matched` with `320/320 mac`, `600/600 AMD`, `320/320 mac2 after one retry`; `Not this` includes a stub or a signer-only HMAC from any other URL.
- Home's muted block has one line: `A receipt is not a check.`
- Status has 12 rows: HoloIO-1 served `On. 5.25M. One URL. Exact.`; receipt on success `On. Not a check.`; key on Solana `On. Two witnesses.`; HoloIO-2 `On Hugging Face. Not served. Not exact. 394/436 on seed 7007.`; `/v1/models` listed, canonical false, memo `2XQFMZ7b…` is a hash list, not a manifest; Bench, second verifier, audits, retrain, listing and paid traffic, and coin are `Not yet`; `aichat.fyi` is plain text, not a link. The muted line under the table is `a stale manifest slot returns 409.`
- Bench stays out of the nav and unlinked; Status says Bench `Not yet` until `rpc.holosol.xyz/holoio/v1/bench` returns a finished cycle. The future Bench page spec (not built): one table, rows only for suites in the cycle, model cell is whatever was served, four numbers on our side (score, USD per item, tokens in and out, time p50 and p95), other side cited number and date or `Unmatched`, muted harness name and commit under the row (absent when the source did not name a harness and the other side is `Unmatched`), `Saturated` where applicable, and no beat, win, or frontier wording.
- No percent sign appears anywhere. The word `exact` appears only in Status `One URL. Exact.` and `Not exact.` Receipt uses `matched`. 394/436 on seed 7007 is the only score. No seed 3003, `391/436`, gate-passed claims, gate 4 claims, public verifier claims, competitor or frontier line, Condor, PlayStation, RunPod, HoloIO-3, hfindex, fleets, Cherry, Forever Magnet, router that picks, refusal test, benchmark wishlist, beat/win language, or unmatched/saturated/harness copy before a finished cycle. Home carries no 5.25M or weights claim.
- Tokens, spacing scale, three type sizes, concentric radii, 44px tap targets, and transform/opacity-only motion are fixed in `tailwind.config.ts`, `src/index.css`, and the UI components.
- No external fonts, scripts, images, or links. No `curl`, emoji, gradients, glow, or glass.
