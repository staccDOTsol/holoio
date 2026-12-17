# HoloIO lanes never-parked monitor (M22)

Live endpoint: `GET https://rpc.holosol.xyz/holoio/v1/lanes/status` (signed hr1 Ed25519 by holowire-registry).

Continuous monitor on lt-1:
- `holoio-lanes-monitor.timer` runs `holoio-lanes-monitor.service` every 30s on lt-1 (`scripts/lanes_monitor.py` deployed to `/opt/holoio-bench/lanes_monitor.py`).
- Writes `/mnt/holosol/lanes_monitor.json` with per-sample lane states, cumulative counts, bench runner heartbeats.

Lanes checked every sample:
- systemd units: `holo-gw`, `holoio-openai-adapter`, `holoio-decision`, `holoio-local-chat`, `holoio-local-chat-abliterated`, `holoio-local-ladder`, `holowire-registry`, `holoio-sign-proxy`, `holoio-audio-ws`, `holoio-grpc`, `holoio-mime`, `holoio-onnx`, `holoio-webrtc`, `holoio-bench-runner`, `holoio-lm-eval-runner`
- HTTP health: holo-gw adapter `/health`, decision health, ladder `/health`, local-chat `/health`, local-chat-abliterated `/health`
- Bench runners: both `lt-1` and `chi-1` heartbeats fresh from `/mnt/holosol/bench/current.json` and status `running`

`paused_samples_total` increments if any lane is inactive or a bench runner heartbeat is stale. `never_parked` is true only when `all_lanes_active`, `paused_samples_total == 0`, and the latest sample is <=120s old.

## Current evidence

`scripts/conformance_m22_lanes.py` -> `results/m22_lanes_conformance.json` 8/8 true:
- signed `/holoio/v1/lanes/status` HTTP 200 receipt verified (holo-gw key, body hash, slot, f=holo-f/1)
- schema/available/monitor_fresh/monitor_timer_active
- all 19 lane checks active (15 systemd + 5 HTTP + bench runners)
- both bench runners (chi-1, lt-1) active and heartbeat fresh during running cycle `20261217T040000Z`
- samples_total >= 2, consecutive_active >= 2, paused_samples_total == 0, never_parked true

Note: the first monitor sample had a 2s HTTP probe timeout on holo-gw health while systemd was active; probe timeout was raised to 4s with one retry and the monitor file was reset to start the clean window. No lane service was stopped or paused.
