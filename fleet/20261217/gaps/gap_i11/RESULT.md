# RESULT — gap_i11 / I11

**Item:** I11 — Web + WebGPU door: drop a file, train small bases in browser (GaNsZO), wallet-signed manifest
**Current status before this worker:** miss (site Specialize said "The browser form does not train; no WebGPU/GaNsZO training")
**Proposed status:** **partial** (substantially advanced, local evidence real; live site not redeployed and no real browser/wallet extension run)

## Justification

Built the actual door and integrated it into the site source + local production build:

- **Drop a file:** browser-side `.jsonl` / `.json` / `.txt` / `.md` parser (no upload, no network calls in page/module). Refuses bad lines with reasons and rejects oversized/empty files.
- **Train small bases in the browser with forward-only zeroth-order updates (GaNsZO-like):** dependency-free tiny byte-level MLP (`hidden=8`, dynamic vocab from dropped file, sample has 535 params). Antithetic finite-difference gradient estimate over random Gaussian directions, gradient-normalized step; only scalar forward losses; `backprop_calls=0`; no backward shader/function; no activation cache surviving perturbation evaluations.
- **Real WebGPU compute path:** WGSL cross-entropy kernel (partial loss per position + reduction) compiles clean and executes through the Dawn `webgpu` runtime on this host's Vulkan AMD/RADV adapter; GPU loss matches CPU reference within `1e-4`; same-config GPU training final loss matches CPU within `0.01` with same >19% train dropout and held-out improvement; CPU fallback when `navigator.gpu` is absent.
- **Bigger bases go to a paid node job:** bases beyond browser budget (`>65536` params or bigger-base selection) are refused in-browser with `BIGGER_BASE_REQUIRES_PAID_NODE` and emit a `holoio/node-job-request/1` shape against `/holoio/v1/compute/rent` (`requires_payment: true`, `paid: false`, no payment sent).
- **Wallet-signed manifest:** canonical JSON signed with Solana wallet `signMessage` (Ed25519), base58 signer address, `manifest_hash`, `signature_b64`; includes spec stage-6 fields `{base_hash, adapter_hash, parent, owner, domain, eval_report}`; `status: local_signed_unpromoted`, `canonical: false`, `promoted_at_slot: null`, `browser_speed: unmeasured`. Verified with an Ed25519 mock provider implementing Solana `signMessage`; tamper fails, wrong owner refused.
- **Browser training speed is unmeasured:** no browser timing or speed claim; page/module report loss/steps/backend only.
- **Site Specialize update:** old "browser form does not train" copy removed from `site/src/pages/Specialize.tsx`; dropzone, train button, backend/loss display, bigger-base request, wallet connect/sign/download, and unmeasured-speed copy added. Local `npm run build` succeeds and prerendered `site/dist/specialize.html` contains the door markers, no `%` in visible text, and the WGSL kernel chunk `dist/assets/webgpu_kernel-*.js`.

Why **partial** and not **pass**: the live `https://holoio.app/specialize` was **not** redeployed (no Cloudflare/Wrangler credential in this worker cwd), so the live site still returns the old "does not train" copy. WebGPU was run via Dawn (`webgpu` npm) on this host, not in a real Chrome/Firefox browser tab, and wallet signing was tested with a mock provider, not a real Phantom/Solflare extension.

## Files added / changed

Added:
- `web/web_door.mjs` — drop parser, deterministic dataset/vocab/split, tiny byte MLP, CPU forward-only loss, trainer, manifest builder, wallet sign/verify, pure-JS SHA-256/canonical JSON/base58.
- `web/webgpu_kernel.mjs` — forward-only WGSL loss shaders + WebGPU engine.
- `web/webgpu_train.html` — standalone browser Web + WebGPU door page (dropzone, train, wallet manifest, paid node job panel).
- `web/test_web_door.mjs` — 21 Node tests + evidence writer.
- `web/package.json`, `web/examples/solana_idl.jsonl`, `web/examples/notes.txt`.
- `web/node_modules/webgpu/` — pruned Linux x64 Dawn runtime (21 MB) used by the deterministic local WebGPU test; `WEBGPU_MODULE_PATH` or `npm install` can replace it.
- `site/` — fetched site source from GitHub `staccDOTsol/holoio@main` + updated `site/src/pages/Specialize.tsx`, `site/src/lib/web_door.mjs`, `site/src/lib/webgpu_kernel.mjs`, `site/src/lib/webDoor.ts`, `site/scripts/uat.mjs`, `site/README.md`; built `site/dist/`.
- `scripts/webgpu_door_live_probe.py` — read-only live vs local Specialize probe.
- `tests/test_web_webgpu_door.py` — 5 Python unittest checks over evidence/site/static files.
- `docs/WEB_WEBGPU_DOOR.md` — implementation, commands, evidence, limitations, deploy steps.
- `results/web_webgpu_door.json` — full test matrix + CPU/WebGPU training + signed manifest evidence.
- `results/webgpu_door_live_vs_local.json` — live vs local site probe evidence.

Changed:
- `site/src/pages/Specialize.tsx` — Web + WebGPU door integrated, old non-training copy removed.
- `site/scripts/uat.mjs` — updated Specialize expected copy for the new door.
- `site/README.md` — updated Specialize rule line.

Not changed: `SPEC.md`, `SPEC_HOLOIO.md`, `scripts/spec_v050_audit.py`, `spec_reindex.json` (I11 audit still reflects live site state; update after live deploy).

## Commands run

```bash
cd /root/holoio-swarm/workers/gap_i11
node --check web/web_door.mjs
node --check web/webgpu_kernel.mjs
node --check web/test_web_door.mjs
node web/test_web_door.mjs

cd site
/opt/node-v24.11.1-linux-x64/bin/npm install --no-audit --no-fund
/opt/node-v24.11.1-linux-x64/bin/npm run build

cd /root/holoio-swarm/workers/gap_i11
/root/holoio/.venv/bin/python scripts/webgpu_door_live_probe.py
/root/holoio/.venv/bin/python -m unittest tests.test_web_webgpu_door -v
```

## Test counts

- `node web/test_web_door.mjs`: **21/21 passed**, 0 failed (includes real WebGPU/Dawn loss + training, WGSL static forward-only checks, CPU vs GPU parity, Ed25519 manifest sign/verify/tamper, drop parser, bigger-base paid node request, site built Specialize page checks).
- `tests.test_web_webgpu_door`: **5/5 passed**.
- `site npm run build`: TypeScript check + Vite client + SSR + prerender succeeded; emitted `dist/assets/webgpu_kernel-B1QbB2Dk.js`.
- Site build command counts as build verification, not a browser UAT (Chrome not installed in this worker).

## Evidence paths

- `results/web_webgpu_door.json` — 21 test rows, summary `{total:21,passed:21,failed:0,ok:true}`; CPU training loss `3.406858 -> 2.747117` (drop `19.3651`), held-out `3.418842 -> 3.146831` (drop `7.9562`), 542 forward evals, 0 backprop; WebGPU/Dawn loss `3.406857 -> 2.747115`, held-out `3.418842 -> 3.146837`, 0 backprop, backend info `amd / rdna-2 / radv Mesa 25.2.8`; signed manifest `signer EaYVi3Ss…`, hash `a1e1e19b…`, verify true, tampered false.
- `results/webgpu_door_live_vs_local.json` — local `site/dist/specialize.html` has door markers (`local_build_has_door: true`); live `https://holoio.app/specialize` HTTP 200 still has old phrase (`contains_old_does_not_train: true`, `live_deployed_with_door: false`).
- `site/dist/specialize.html` and `site/dist/assets/webgpu_kernel-B1QbB2Dk.js` — local built site output.
- `docs/WEB_WEBGPU_DOOR.md` — full method, commands, honest limits, deploy step.

## Remaining gap / exact blocker

1. **Live deploy:** Need Cloudflare/Wrangler credentials for the `holoio` Worker (custom domain `holoio.app`). None are present in this worker cwd, so `cd site && npm run deploy` could not be run and no `live_deployed=true` claim is made. Exact next step: deploy built `site/` with existing operator credentials, then re-run `scripts/webgpu_door_live_probe.py` and flip the `site Specialize` audit evidence.
2. **Real browser tab:** No Chrome/Chromium/Firefox binary is installed in this headless worker; WebGPU was verified via Dawn (`webgpu` npm) using the identical WGSL/module. Real browser click/drop/UI E2E and `navigator.gpu` device selection remain unexercised.
3. **Real wallet extension:** Wallet `signMessage` was exercised with an Ed25519 mock provider matching Solana semantics; Phantom/Solflare extension connection and on-chain promotion remain unexercised.
4. **Paid node job:** Bigger bases emit the paid node job request shape only; no live payment and no node training job were executed.
5. **Method/label honesty:** GaNsZO 2612.07143 is cited as authors report; this is a GaNsZO-like forward-only antithetic finite-difference trainer, not a reproduction of paper numbers, and 43% memory reduction vs HiZOO is not independently verified. Memory numbers are accounted step floats (`Float32`), not process RSS/GPU driver memory. Browser speed is unmeasured.

## Live vs local/sim distinction

- **Live tested:** read-only `GET https://holoio.app/specialize` in `scripts/webgpu_door_live_probe.py` returned HTTP 200 and still contained the old "does not train" phrase; it does **not** serve the new door.
- **Local real compute:** WebGPU compute was actually executed on a real Vulkan adapter via Dawn (AMD RADV, Mesa 25.2.8), not simulated; WGSL compiled and ran. Wallet signing uses real Ed25519 signatures (mock provider wrapper).
- **Local build:** React/Vite site builds and prerenders with the new Specialize door.
- **Not live deployed:** `live_deployed=false`.
