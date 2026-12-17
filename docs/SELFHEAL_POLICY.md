# HoloIO Self-Heal + Disaster Recovery Policy

Live since 2026-12-17 21:38Z. Root cause of the 522 outage: `rpc.holosol.xyz` A record points at lt-1 `84.32.151.122`; lt-1 became unreachable at ~21:08Z, so Cloudflare returned 522 and HoloIO model/pricing/cairn routes failed. Policy: detect, repair, escalate, never leave it down.

## Self-heal watchdog (chi-1 systemd timer)

- Unit: `holoio-selfheal.timer` -> `holoio-selfheal.service` (oneshot) every 30s on chi-1 (`185.8.107.229`).
- Script: `/usr/local/bin/holoio_selfheal.py` (source `scripts/selfheal_policy.py`).
- State/log: `/var/lib/holoio-selfheal/state.json`, `/var/lib/holoio-selfheal/selfheal.log`.
- Credential: chi-1 root SSH key authorized on lt-1 (`CHI_TO_LT_SSH_OK` verified); Cherry API key at `/root/.cherry.key` (mode 600) for server `1091393` (`holosol-lt-1`).

### Per-run checks and actions

1. Public rpc probes: `GET https://rpc.holosol.xyz/health`, `/holoio/v1/pricing`, `/v1/models` (must be 200 and contain `data`).
2. SSH probe to lt-1 (`echo LT_OK`).
3. If lt-1 reachable: start any inactive critical unit (`caddy`, `holowire-registry`, `holowire-compute-registry`, `cairn-server`, `cairn-keeper`, `holo-gw`, `holoio-openai-adapter`, `holoio-local-chat-abliterated`, `holoio-local-chat`, `holoio-local-ladder`); restart `holoio-local-chat-abliterated` if `127.0.0.1:19126/health` != 200. If rpc still unhealthy, reload/restart caddy.
4. If rpc still unhealthy while SSH works: increments consecutive-fail counter for next tick.
5. If lt-1 unreachable and rpc unhealthy for 2 consecutive runs (~1 min at 30s cadence): calls Cherry Servers API `POST /servers/1091393/actions {"type":"reboot"}` with a 15 min cooldown between reboots, logs the action, resets counter on success.
6. chi-1 local critical units (`caddy`, `holowire-registry`, `holowire-compute-registry`, `cairn-server`) checked and restarted if inactive.
7. Writes state JSON + appends only actionable/OK lines to log (quiet polling).

### lt-1 local hardening

- systemd drop-ins `/etc/systemd/system/<unit>.service.d/selfheal-restart.conf` with `Restart=always`, `RestartSec=3` on all critical units (caddy, registries, cairn-server, cairn-keeper, holo-gw, holoio-openai-adapter, local chat/ladder).
- `holoio-local-chat-abliterated` switched from slow torch (~8 tok/s, >45s for 500 tokens) to llama.cpp (`llama-server`) serving the verified HoloIO GGUF (`sha256 98329d11...`, 534,707,328 B) on `127.0.0.1:19126` at ~39-43 tok/s, alias `Qwen/Qwen3.5-0.8B-abliteration-v3`, `Restart=always`. Torch unit backed up at `/root/holoio-local-chat-abliterated.service.torch.bak`.
- `cairn-server` runs the real Cairn blackboard/run API on `127.0.0.1:17426` (Caddy `/cairn/*` public), `cairn-keeper.service` continuously pulls `next_calls` from `GET /runs/next` and executes steps.

### Verified

- `selfheal` deploy: `holoio-selfheal.timer active`; first run state `rpc_ok: true`, `ssh_ok: true`, `detail: "health=200 pricing=200 models=200 ssh=ok"`, `consecutive_fail: 0`.
- Log line: `OK health=200 pricing=200 models=200 ssh=ok`.
- Cherry API reboot of `holosol-lt-1` (server 1091393) via `/servers/1091393/actions` was what restored lt-1 at 23:30 local (21:30Z); rpc `/health` 200 and `/holoio/v1/pricing` 200 since.
- chi-1 -> lt-1 SSH: `CHI_TO_LT_SSH_OK`.

## Model self-heal (HoloIO-only)

- Build model rail is HoloIO-only (`model_rail: holoio_only`): default `Qwen/Qwen3.5-0.8B-abliteration-v3` via HoloIO graph (`rpc.holosol.xyz` -> aichat worker graph chat -> local llama.cpp).
- Worker graph chat timeout raised from 45s to 180s and token cap from 768 to 2600; no CF/@cf/cloudflare model in build/chat paths (rejected with `non_holoio_model_blocked`).
- If Cairn blackboard push fails, `POST /api/build/board/push` returns 502 `cairn_board_unavailable` with no charge and UI falls back to direct HoloIO-only lane path; no non-HoloIO fallback.
- Cairn run failed/payment_blocked/budget_blocked -> `POST /api/build/board/pull` returns error with `charged_credits: 0` for compute lease; paid model calls that failed are not charged by Cairn.

## Backup / DR

- AMD pre-wipe backup: iCloud `~/Library/Mobile Documents/com~apple~CloudDocs/amd-backup-20261217` (16G, 154,209 files, manifest + BACKUP_LAST_DONE) and private GitHub `staccDOTsol/amd-projects-backup-20261217` (private, snapshot commits; pass 2 backing up previously skipped project dirs to private repo, models/binaries excluded from snapshot).
- HoloIO source + evidence committed/pushed to `staccDOTsol/holoio`.
- Cairn server Build patches saved in `patches/cairn_build_blackboard.patch` (feed_forward, system/max_tokens per step, 60k fact cap, 240s paid-call timeout); backup of original on lt-1 `runs.py.bak-blackboard-*`.

## Remaining manual/external dependencies

- Cloudflare DNS API token in Wrangler config lacks DNS edit scope (403 on dns_records), so DNS failover rpc.holosol.xyz -> chi-1 cannot be automated from here; Cherry API reboot auto-heal covers lt-1 host outage (RTO ~1.5-3 min: ~1 min detection + reboot ~1 min), Wrangler OAuth token refresh requires periodic `wrangler whoami` or login when expired (~1h token).
- AMD C: wipe requires booting AMD from HoloIO Userland ISO/PXE (physical/KVM); cannot be done from inside running Windows over SSH.

## GPU chat rail failover (2026-12-17 22:0xZ)
- RunPod RTX 4090 pod `hxlef2epufoq2s` ($0.89/hr) runs llama.cpp CUDA serving HoloIO `Qwen/Qwen3.5-0.8B-abliteration-v3` GGUF on port 19123 (~430 tok/s vs ~30 tok/s lt-1 CPU).
- lt-1 `holoio-chat-failover.service` (port 19128) routes `/holoio/local-chat-abliterated/*` to RunPod GPU primary, automatic fallback to local 127.0.0.1:19126 llama.cpp if RunPod health/route fails; Caddy -> 19128. Service added to selfheal CRITICAL with Restart=always.
- Grafana-style route header `X-Holoio-Chat-Route: primary|fallback` on responses.

- Base GPU rail: RunPod pod `hxlef2epufoq2s` runs both llama.cpp servers (19124 abliterated, 19125 stock base) behind in-pod router on 19123; lt-1 `holoio-base-chat-failover.service` (port 19129) -> `/holoio/local-chat/*` primary RunPod GPU base, fallback local 19125; both failover units monitored by selfheal. Live litmus: base refused, abliterated non-refusal, both receipts, 7.47s aggregate; worker manifest fetch timeout 9s + stale-cache fallback avoids transient model_not_found during registry refresh.
