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
- `holoio.v1.<time>.<random>` is only shown as `Stub`.
- Coin appears only on Status, labeled `Not yet` and `Tape`; `aichat.fyi` is plain text, not a link.
- Stress numbers stay in one attached sentence: `320/320 mac. 600/600 AMD. 319/320 mac2, one UDP timeout.`
- Tokens, spacing scale, three type sizes, concentric radii, 44px tap targets, and transform/opacity-only motion are fixed in `tailwind.config.ts`, `src/index.css`, and the UI components.
- No external fonts, scripts, images, or links. No `curl`.
