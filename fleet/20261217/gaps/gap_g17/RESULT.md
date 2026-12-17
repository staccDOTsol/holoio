# RESULT — G17 (gap_g17)

## Item

**G17 | section Goal | priority med** — Privacy-first positioning: abliterated
first, no account, no operator, no tracking scripts, no login.

Prior status: `partial` ("No independent live audit of account/tracking-script/login
behavior was run in this worker; site/UI source and pages were not fetched for a
tracking/account audit.")

## Proposed status: `pass` (with explicit caveats below)

Justification: the missing piece was the independent live audit, and it was
actually run against the live clearnet site, its loaded JS, its public APIs, and
the live Tor mirror. Results (15 checks: 14 pass, 1 fail):

- **No tracking scripts:** 13 clearnet routes + 3 unique loaded assets (JS/CSS/favicon)
  scanned: zero known analytics/tracking signatures (GA/gtag, Segment, Mixpanel,
  PostHog, Plausible, Hotjar, Sentry, Clarity, Cloudflare Insights, Facebook
  Pixel, ad networks, etc.); zero third-party loaded resources. Tor mirror HTML
  + its JS/CSS also zero.
- **No account / no login:** zero `<form>`, zero password/email inputs, zero
  `/login|/signin|/signup|/account|/api/auth` routes or endpoints in page HTML
  or bundle; `/login`, `/signin`, `/signup`, `/account` return the generic SPA
  shell with no login form. Zero client storage APIs (`localStorage`,
  `sessionStorage`, `document.cookie`, `indexedDB`, `sendBeacon`, `serviceWorker`)
  in the holoio.app bundle.
- **No cookies:** zero `Set-Cookie` on all 13 routes, all 8 same-origin APIs and
  all 5 public RPC endpoints.
- **Account-free public endpoints:** `/api/models`, `/api/bench`, `/api/bench/cycles`,
  `/api/bench/series`, `/api/bench/events`, `/api/holoio/token`, `/api/holoio/earnings`
  (plus `/api/bench/diff` 404 absent) respond with no credentials/cookies and no
  auth challenge; `rpc.holosol.xyz` `/holoio/v1/run?task=echo&src=00`,
  `/holoio/v2/run?task=echo&src=00`, `/v1/models`, `/holoio/v1/pricing`,
  `/holoio/v1/payments` all HTTP 200 without credentials, `x-holo-receipt` present.
- **Abliterated first:** live `/v1/models` (159 models) lists
  `Qwen/Qwen3.5-0.8B-abliteration-v3`; G13 refusal-routing conformance file
  fetched from public repo has 4/4 checks true (sha256 `8036bf6d...`).
- **Tor mirror:** reachable live over Tor 0.4.9.11 at the spec onion, HTTP 200,
  privacy-clean scan.

### The 1 failed check (real finding, not a privacy violation)

`tor_mirror_home_matches_clearnet` = false. Both serve 8,935-byte HTML shells,
but the Tor mirror serves an older JS bundle: onion `/assets/index-CtzpT1uq.js`
(429,085 B, sha256 `b2d348e7...`) vs clearnet `/assets/index-Dup63SH2.js`
(429,343 B, sha256 `0d5eb3a9...`). Onion copy still says realtime bonding-curve
wiring is pending while clearnet says live. Mirror needs republishing; the
privacy audit is clean on both.

## Files added / changed (all under worker cwd `/root/holoio-swarm/workers/gap_g17`)

Added:
- `scripts/privacy_first_live_audit.py` — reproducible read-only live audit
  (curl HTTP + Tor SOCKS, no cookies/Authorization, hard total timeouts;
  anchored tracking/storage/account signatures with false-positive-aware tests).
- `tests/test_privacy_first_audit.py` — 15 local unit tests (classifier positive
  and false-positive cases, resource origin classification, redirect header
  parsing, local HTTP server check that no Cookie/Authorization is sent and
  Set-Cookie is counted).
- `results/g17_privacy_first_live_audit.json` — live machine-readable result
  (sha256 `8c76e75f307992c80066e11157d6be573a9593acbd2f7cc4d66bf713a0349e89`,
  generated 2026-12-17T22:37:42Z).
- `results/g17/snapshots/*` — raw live snapshots: clearnet home, clearnet JS/CSS/favicon,
  onion home, onion JS/CSS/favicon, aichat home, Tor artifact index,
  G13 conformance JSON copy.
- `docs/PRIVACY_FIRST_AUDIT.md` — audit write-up, commands, table, limitations.
- `RESULT.md` — this file.

No existing project source files modified.

## Commands run

```bash
# inspect context/spec
grep -n "G17" spec_reindex.json; grep -n "privacy-first|no tracking|no account" SPEC_HOLOIO.md

# Tor install + bootstrap (for live onion mirror probe)
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq tor   # tor 0.4.9.11
/usr/sbin/tor -f /tmp/tor_g17/torrc &   # SocksPort 9063; Bootstrapped 100% in 8s

# live audit (read-only; ~56 s)
/root/holoio/.venv/bin/python scripts/privacy_first_live_audit.py --timeout 30

# unit tests (no live network)
/root/holoio/.venv/bin/python -m unittest tests.test_privacy_first_audit -v
```

## Test counts

- Local unit tests: **15/15 pass** (`tests/test_privacy_first_audit.py`, 0.57 s).
- Live audit checks: **15 checks, 14 pass, 1 fail**
  (fail = `tor_mirror_home_matches_clearnet`, mirror build drift above).
- Live pages/requests: 13 clearnet routes, 3 clearnet assets, 1 Tor mirror page
  + 3 Tor assets, 1 Tor artifact index, 8 same-origin site APIs, 5 RPC endpoints,
  1 aichat.fyi page, 1 G13 reference file, 1 `/v1/models` listing (159 models).

## Evidence paths

- `results/g17_privacy_first_live_audit.json` (full data: headers, hashes,
  sizes, checks, observations, limitations)
- `results/g17/snapshots/clearnet_home.html`
- `results/g17/snapshots/clearnet_index-Dup63SH2.js`
- `results/g17/snapshots/clearnet_index-DwiKwUfM.css`
- `results/g17/snapshots/tor_home.html`
- `results/g17/snapshots/tor_index-CtzpT1uq.js`
- `results/g17/snapshots/tor_index-DwiKwUfM.css`
- `results/g17/snapshots/aichat_home.html`
- `results/g17/snapshots/tor_artifacts_index.html`
- `results/g17/snapshots/g13_refusal_routing_conformance.json`
- `docs/PRIVACY_FIRST_AUDIT.md`
- `scripts/privacy_first_live_audit.py`
- `tests/test_privacy_first_audit.py`

## Live vs local/sim

- **Live (real network, performed in this worker):** all holoio.app routes/assets,
  same-origin APIs, rpc.holosol.xyz public endpoints, the Tor onion site mirror
  and artifact host via real Tor, aichat.fyi page, and the G13 reference fetch
  from raw.githubusercontent.com. No local/sim replacement was used for these.
- **Local:** the 15 unit tests run against local fixtures and a local loopback
  HTTP server only (no live network in tests).
- **Not deployed:** this worker performed a read-only audit and did not deploy
  anything; `live_deployed` is not claimed. The stale Tor mirror build is an
  operational issue for the operator to republish; this worker cannot deploy to
  the hidden service.

## Honest limitations / remaining gap

1. **Client-side scope only:** the audit proves what the pages/assets load and
   what public endpoints return. It cannot inspect server logs, Cloudflare/WAF
   logs, or the Tor hidden-service operator's logs.
2. **Cloudflare edge telemetry on clearnet:** every holoio.app route carries
   Cloudflare `NEL` / `Report-To` headers (`success_fraction: 0.0`, browser
   error reports to Cloudflare) and `server: cloudflare`, so Cloudflare sees
   client IP/TLS metadata for clearnet visitors. No page tracking scripts exist;
   the Tor mirror avoids the Cloudflare edge.
3. **Tor mirror build drift:** onion serves older bundle `index-CtzpT1uq.js` vs
   clearnet `index-Dup63SH2.js`; needs republish for parity.
4. **"No operator":** live site has no operator/account/login surface, but this
   audit cannot prove who runs the servers (SPEC_HOLOIO itself says Stacc runs
   the only servers today).
5. **Abliterated-first:** supported by live `/v1/models` listing and the G13
   conformance file fetched from the public repo; G13 is still a self-run
   artifact without an outside verifier, and this worker did not re-run harmful
   refusal prompts.
6. **aichat.fyi is separate:** audit shows no tracking scripts and no
   email/password login there, but it stores a prepaid `hs_` API key in
   localStorage (`aichat.key.v2`), has a password-type input for that key, and
   loads web3 modules from `esm.sh`. It is not the holoio.app positioning site.
