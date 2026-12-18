# 2026-12-18 chi-1 disk-full / paid RPC incident and recovery

## Symptoms
- `POST https://holosol.xyz/rpc` returned `{"code":-32603,"message":"upstream RPC unreachable"}` for Solana methods even after x402 payment settled.
- Arena siblings (`starswar`, `staccgoldmine`, `staccstake`, `torosol`) frequently timed out at 8–12s; `wares.json` stuck behind stale snapshots.

## Root causes
1. `/mnt/ledger` on `holosol-chi-1` was 100% full (176 MB free) from a 113 GB orphan `tmp-snapshot-archive-482798175.tar.zst` plus a 29 GB `agave-validator` log.
2. `holo-agave` stopped its RPC service at 00:23 UTC after `SnapshotPackagerService` failed to archive accounts due to ENOSPC; `127.0.0.1:18899` and archive `127.0.0.1:8888` were not listening while `holo-gw` pointed `HOLO_LEAF_URLS`/`HOLO_ARCHIVE_URL` at them.
3. `holo-disk-reaper.service` was silently OOM-killed every 5 minutes because its unit had `MemoryMax=16M`.
4. `holo-gw` health leaf failed and `holo-old-faithful` archival RPC was inactive since Dec 17 20:30 UTC.
5. Arena Worker `wares.json` route could trigger nested arena refreshes from sibling workers (recursion) and served stale isolate-local snapshots past TTL; starswar snapshot edge cache TTL was 30s (cold refresh took ~9–13s).

## Fixes
- Removed orphan snapshot archive + oversized agave log; `/mnt/ledger` free space restored (~170→229 GB), `/` 77% used with ~200 GB free.
- Patched `holo-disk-reaper`:
  - `MemoryMax=256M` (unit file), reaper now runs cleanly (`disk_emergency:false`, max_used ~74%, min_free ~185 GiB).
  - emergency stop threshold 90% → 96%.
  - preserve active nested snapshot dirs; cap active agave log at 1 GiB.
- Restarted `holo-agave`; downloaded full snapshot `482798175` (116.6 GB) + incremental `482856587`, rebuilt 424k+58k snapshot entries and accounts index, replayed to tip.
  - `getHealth` → `"ok"` at 04:07:04Z; slot `482865855`.
  - `holo-gw /health` leaf 0 `healthy:true`, slot `482865854/482866059`.
- Restarted `holo-old-faithful` (faithful-cli, 11/12 epochs loaded, `127.0.0.1:8888` JSON-RPC + 8889 gRPC active).
- Arena Worker `holosol-xyz` version `f44f46cb-c05e-4e5d-9104-c846b4bb842d` (commit `26ce39c`):
  - `wares.json` always cacheOnly (no refresh recursion; only `/api/x402/arena` or authorized `fresh=1` refreshes).
  - never serve isolate/edge snapshot beyond 180s TTL; cacheOnly falls through to current KV snap.
  - starswar worker `e7acbc6e-6b0f-4a9f-b521-6e8bf3891d88`: snapshot edge cache 30s → 300s, memory 20s → 60s.

## Payment / RPC verification
- Pre-recovery settlement (PayAI feePayer): tx `3MoHJJRq4hpUUUsLuSXYY17RN2xTiDJYK3i2rNmgfPDpRgg2Ci4r8UjEyDnGg5nSC33mhJQJkuPBTmugZ1q5qt1S`, slot `482844732`, blockTime `2026-12-18T02:50:32Z`, err null, fee 10060, feePayer `CjNFTjvBhbJJd2B5ePPMHRLx1ELZpa8dwQgGL727eKww`, USDC delta `331n… -100`, `Eimgzi… +100` (100 micro-USDC = $0.0001). Its RPC response was `-32603 upstream RPC unreachable` due to the outage.
- Post-recovery paid calls (rotation bot, `holosol_session.ts --rotate-usdc-one`):
  - `settledCount: 1`, `attemptedCount: 1`, `ok: true`, `rpcSlot: 482865081`, HTTP 200.
  - tx `TD76SAMrzaa4gvZt3a8LwTbj7KzF1xjuFWBFA6rSbcFU1U8j6tiSHtdUJ87k2q9TXFTaBcYrtGpJJUdV94J6rLe`, slot `482865573`, blockTime `04:06:03Z`, err null, fee 10050, feePayer `DGPxUsg8CXEAaniz7Qo5jXJpn5oGGBtWKQGcF2Z9XjKi` (Kobaru), USDC delta `331n… -100`, `Eimgzi… +100`; `paymentResponse.success: true`.
- Second paid call at 04:21 UTC: `settledCount: 1`, `ok: true`, `rpcSlot: 482869730`, facilitator Ultravioleta; tx `2SMm3Dnu11VmEowB26jsQPvYbbr2bcpL2LaTP33SNQNirteGt1BsirXufmYWsizPNugo3vmH16nC6hy56GF3KqZJ`, slot `482869735`, blockTime `04:21:10Z`, err null, fee 10060, feePayer `F742C4VfFLQ9zRQyithoj5229ZgtX2WqKCSFKgH2EThq`, USDC delta `331n… -100`, `Eimgzi… +100`; funnel recorded stacc `settled_200 getSlot /rpc` at `04:21:10`.
- Trial `POST https://holosol.xyz/rpc` with `X-Holosol-Trial: 1` returns real data:
  - `getSlot` → `482865856` HTTP 200 in 0.256s.
  - `getLatestBlockhash` → context slot `482865878`, blockhash `5KNZ6CDk6ZutqcxUX4dtjHf6ijGgvKVVPL5KZEgs7eSH`.
  - `getBalance` for `331n…` → `value: 5254666` lamports.

## Arena / paywall status at 04:07Z
- Arena snapshot `2026-12-18T04:07:49.081Z`: **19/19 live**, `toroSolNavSol: 3.2895`, games `77`, playable `47`; `wares.json` timestamp matches `04:07:49.081Z`.
- Paywall throttling + display fix (Worker `324b240c-229e-49e9-a580-4cdad0fe1f26`, commits `a0aef61` + follow-up):
  - Known scraper UAs (`noti-milo-rpc`, `rpchub`, `fcb-relay`, `rpcscan-prober`, `lumiere-paycheck-prober`, `myrpc/`) on unauthenticated EVM RPC: max 1 x402 challenge per IP+path per 10 min (durable KV); same path second request returns `429 retry-after: 600`.
  - EVM per-path cap 2/min per IP; cross-path EVM per-IP cap 4/min durable KV; placeholder/empty UA (`unknown`, `undefined`, `null`, blank) rejected `429 -32029`.
  - Legitimate requests still receive HTTP 402 with `payment-required` + all `x-holosol-*` discovery headers (verified).
  - Displayed `challenges402PerHr` previously multiplied the 15m rolling bucket by 4 (~2736/hr) while node `external_402s_60m` was 683 (a trailing-60m count); now reports the node 60m event count directly → **675/hr at 04:35Z** (lt-1 220 + chi-1 463 ≈ 683).
  - Recent 25-record sample at 04:33Z: 13×429, 9×402, 3×200; unknown EVM probes dominated by 429.
- PayAI Bazaar: fresh recrawl at `04:36:17.532Z` puts `https://holosol.xyz/rpc` at offset 1 (rank ~2) of the top-100 list; 9 accepts all use deterministic PayAI feePayer `CjNFTjvBhbJJd2B5ePPMHRLx1ELZpa8dwQgGL727eKww`. Earlier drift: offset 60 at 04:08Z, 71 at 04:28Z, 80 at 04:33Z; recovered from 441.
- No outside buyer has settled yet: treasury USDC ATA `GpbdS3gc7c78u9GdYehUiSnTQEoF52wsdXrpXTWa2dXK` has only 9 inbound USDC events total (7×100 + 2×170 micro-USDC, fee payers DGPx/F742/CjNFT), all matching stacc's facilitator-rotate txs; 0 outside inflows.
- Post-throttle edge sample at 04:36:33Z: 25 records over 18.68s = 19×429, 5×200, 1×402 (~193 402/hr estimate, down from ~3339/hr before EVM throttle); trailing-60m display 686/hr (lt-1 208 + chi-1 479 = 687).

## Remaining
- Snapshot download archives restored: root cause was agave purging the root full archive after bootstrap while the downloaded full stayed in `remote/` (removed on unpack), causing incremental archives to be discarded for lack of a base full archive. Re-downloaded full `snapshot-482798175-7JpV67….tar.zst` (116,589,415,627 bytes) to `/mnt/ledger/snapshots/`; `latest.json` now reports `availableCount: 2` (full + incremental `482870987`), verified via `https://chi1.holosol.xyz/snapshots/latest.json`; snapshot download endpoints return x402 `402` as designed.
- AMD box unreachable/offline; paywall-guardrail initramfs `db7818d5` is published at `https://tinyurl.com/25h5dsnw` (`/i2` + `/u2`) but not installed on AMD.
- Watch scraper 402 rate (04:26Z: ~2424/hr displayed, 100% scrapers, x402Callers 0; lt-1 60m `external_402s_60m` 279) and external buyer funnel; consider additional anti-scraper filtering only if it does not break x402 discovery.
