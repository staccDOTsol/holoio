# x402 compute: "what is good compute" discovery + rent (capability/resources, 24/7 rediscovery)

Live in `scripts/holowire_registry.py` on lt-1 (`holowire-registry.service`, 127.0.0.1:17423), public via Caddy `https://rpc.holosol.xyz/holoio/v1/compute/*`.

## Discovery endpoint

`GET https://rpc.holosol.xyz/holoio/v1/compute/good`

Query params:
- `duration=hour|day|week|month` (default `hour`; hours 1 / 24 / 168 / 720)
- `task=build` (label; default `build`)
- `capability=` / `capabilities=` / `resource=` / `resources=` comma-separated list, e.g. `capability=build,sandbox,gpu`
- capability aliases: `gpu`, `vram`, `ram`, `cpu`, `disk`/`storage`, `container`/`docker`/`oci`, `sandbox`, `isolated`, or any declared offer capability (`build`, `preview`, `deploy`, `html`, `web`, `inference`, etc.)
- resource filters: `gpu=true|false`, `gpu_count=`, `gpu_model=`, `min_vram_gb=`/`vram_gb=`, `min_ram_gb=`/`ram_gb=`, `min_cpu_cores=`/`min_cpu=`/`cpu_cores=`/`cpu=`, `min_storage_gb=`/`storage_gb=`/`disk_gb=`
- flags/filters: `container=true`, `isolated=true`, `sandbox=true`, `verified=true`, `region=`, `provider=`, `runtime=`, `max_usd=`/`max_price_usd=`/`budget_usd=`

Response schema `holoio/compute-good/2`:
- `requirements` normalized filter object
- `offers[]`: each with `id, provider, description, duration, hours, hourly_usd, price_usd, price_micro_usdc, credits_equiv, isolated, container, sandbox, verified, available, capabilities[], resources{cpu_cores,ram_gb,vram_gb,gpu,gpu_count,gpu_model,storage_gb,region,bandwidth_tb,runtime}, score, matched_capabilities[], x402{version,price_usd,accepts[Solana+Base USDC exact]}, quote_expires_unix`
- `selected`: top eligible offer (or `null`)
- `rejected_offers[]`: `{id, provider, reasons[]}` with exact failed capability/resource checks
- `capabilities_known`, `resources_known`, `sources_checked`, `discovered_resources`, `rubric`
- `rediscovery`: `{mode:"24/7", interval_s:30, background_ticks, last_discovery_unix, last_discovery_ms, next_rediscovery_unix, state_file, offers_file}`

Ranking score: verified +3 / base 1, isolated +2.5, container +2, sandbox +1, available +1.5, price bonus `max(0, 1 - hourly_usd)`, requested-capability match +1.25 each, resource presence bonuses. Quotes expire in 60s.

## Rent endpoint

`POST https://rpc.holosol.xyz/holoio/v1/compute/rent`

Body accepts `{duration, task, capability|capabilities, resource|resources, gpu, gpu_count, gpu_model, min_vram_gb, vram_gb, min_ram_gb, ram_gb, min_cpu_cores, min_cpu, cpu_cores, cpu, min_storage_gb, storage_gb, disk_gb, container, isolated, sandbox, verified, region, provider, max_usd, max_price_usd, budget_usd, runtime}`.

- Match: HTTP 402 x402 v2 challenge with `accepts[]` (USDC exact on Solana + Base), `quote` (selected ranked offer), `requirements`, `capabilities_known`, `resources_known`, `what_is_good_compute`, `rediscovery`, `prepaid_alternative` (`POST https://aichat.fyi/api/build/run`, header `X-Holosol-Session`), optional `cairn_passthrough` (`https://rpc.holosol.xyz/cairn/runs`), and a note that external provider settlement requires a verified facilitator.
- No match: HTTP 503 `{ok:false, error:"no_compute_offer_matches_capability_resources", requirements, capabilities_known, resources_known, rejected_offers, what_is_good_compute, offers_file}`.

## Offers registry

`/var/lib/holowire/compute_offers.json` is read on each rediscovery. Accepted shape: `[{"id","provider","description","hourly_usd","isolated","container","sandbox","verified","available","capabilities":[...],"resources":{"cpu_cores","ram_gb","vram_gb","gpu_count","gpu_model","storage_gb","region","runtime"},"x402_url"/"endpoint"}]` or `{"offers":[...]}`. Env `HOLOIO_COMPUTE_OFFERS_JSON` can inject a JSON list; `HOLOIO_BUILD_HOURLY_USD` overrides native hourly price (default 0.05).

Only native offer is built in, no synthetic providers:
`holoio-build-isolate`, `holoio-local`, $0.05/hr, isolated true, container false, sandbox true, verified false, capabilities `[build, cpu, deploy, html, isolated, preview, sandbox, web]`, resources `{cpu_cores:1, ram_gb:1, vram_gb:0, gpu:false, gpu_count:0, gpu_model:"none", storage_gb:1, region:"global", runtime:"worker-v8"}`, billing via aichat prepaid credits, cairn passthrough optional.

## 24/7 rediscovery

- On service start, daemon thread `compute-rediscovery-24x7` runs `_compute_rediscover(force=True)` then sleeps `HOLOIO_COMPUTE_REDISCOVERY_S` (default 30s).
- Each tick fetches three public x402 discovery files (`holosol.xyz`, `rpc.holosol.xyz`, `aichat.fyi` `/.well-known/x402.json`), extracts compute/gpu/container/sandbox/cairn resource hints, reloads the offer catalog, increments `background_ticks`, and writes `/var/lib/holowire/compute_rediscovery.json` (`schema: holoio/compute-rediscovery/1`, `ticks`, `last_discovery_unix`, `last_discovery_ms`, `sources_ok`, `discovered_count`, `offers[]`).
- Per-request snapshot is reused for at most 5s, so any request sees a fresh live snapshot while avoiding fetch amplification. `quote_expires_unix` is `now + 60`.

## Verified live (2026-12-17)

Evidence: `results/build_canvas_x402_compute.json` (all_checks_true, 12/12).

- `good?duration=<hour|day|week|month>&capability=build,sandbox` -> 1 offer each; prices $0.05 / $1.20 / $8.40 / $36.00; schema `holoio/compute-good/2`.
- `good?capability=gpu&min_vram_gb=24&gpu_count=1` -> 0 offers, `selected:null`, rejected reasons `[capability:gpu, gpu_count>=1.0, vram_gb>=24.0]`.
- rent day build+sandbox min_ram 1 max_usd 5 -> 402, 2 accepts, quote `holoio-build-isolate` $1.20, matched `[build, sandbox]`.
- rent month gpu min_vram 80 -> 503 `no_compute_offer_matches_capability_resources` + reasons.
- Rediscovery state file `/var/lib/holowire/compute_rediscovery.json` present after restart; `background_ticks` increment across ticks.

## Not yet verified

- No real GPU/provider offer registered yet; GPU requests correctly 503 until an operator registers a real offer in `/var/lib/holowire/compute_offers.json`.
- No external x402 compute provider settlement executed (no facilitator flow wired beyond 402 challenge/quote).


## Update 2026-12-17 20:53Z: dynamic multi-bazaar live-pass discovery (schema /4)

- No hardcoded provider registry. Catalogs scanned live: Coinbase CDP Bazaar, PayAI facilitator `https://facilitator.payai.network/discovery/resources`, Dexter facilitator `https://facilitator.dexter.cash/discovery/resources`. `HOLOIO_COMPUTE_CATALOGS` JSON can add more.
- Observed scan: 78,548 items total (CDP 53,252 + PayAI 22,418 + Dexter 2,878), 0 failed pages, 23 compute candidates, 21 live pass, 24 live offers.
- Only live passes are added; failed live probes remove offers. Path/text noise filters drop price feeds, oracles, status/terminate/list endpoints.
- Overguess classifier `holoio/compute-classifier/1`: infers capabilities/resources from task/prompt/model text, rounds UP to tiers, unions with explicit filters, exposes `requirements_explicit` + `classifier`.
- Isolated service `holowire-compute-registry.service` on 127.0.0.1:17424; Caddy `/holoio/v1/compute/*` -> 17424. Requests never block on network I/O; cached snapshot served; cold start returns `warming:true` plus native offer.
- Live UAT evidence `results/x402_compute_live_uat.json` all_checks_true 10/10: schema /4, 3 catalogs scanned, GPU offers Miak RTX 3090 $0.13 / RTX 4090 $0.40 / A100 80GB $0.49 / H100 $2.08, GPU hour rent 402 + passthru `https://miak.ai/v1/jobs/paid`, train 7B day rent 402 live duration re-probe $11.76 A100, 18 sandbox offers, VPS month 402 agvps $10.012, build day native $1.20.
- Not done: paid external x402 settlement with a funded wallet; real native build with prepaid key.
