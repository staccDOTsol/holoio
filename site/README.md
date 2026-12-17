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
- The only receipt URL shown is `rpc.holosol.xyz/holoio/v1/run`. Other paths are described as a clock; no stub header is demoed as a receipt.
- Receipt lists the six HoloIO-1 fields, memo `4PQxcE…` read through two RPCs, errors returning no receipt, Replay with the attached stress lines `320/320 mac`, `600/600 AMD`, `319/320 mac2, one UDP timeout`, and what is not a receipt.
- Status has 11 rows: HoloIO-1 served `On. 5.25M. One URL.`; receipt on success is not a check; key on Solana via two witnesses; HoloIO-2 is on Hugging Face, not served, not exact; second verifier, audits, retrain, listing and paid traffic, and coin are `Not yet`; weights are not on a chain; `aichat.fyi` is plain text, not a link. The 409 note sits under the table.
- No percent appears anywhere. The word `exact` appears only in Status `Not exact.` Receipt uses `matched`.
- Tokens, spacing scale, three type sizes, concentric radii, 44px tap targets, and transform/opacity-only motion are fixed in `tailwind.config.ts`, `src/index.css`, and the UI components.
- No external fonts, scripts, images, or links. No `curl`, emoji, gradients, glow, glass, model ladder, or Cherry Servers.
