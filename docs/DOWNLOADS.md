# Downloads, Tor mirror, torrents, desktop clients

**Privacy first. Abliterated first. No operator.** No account. No tracking scripts. Models abliterated by default with signed receipts. Same site hosted on Tor: ngdvblcxyxatwwm453lijliu6kt5lekfieoil6qx6a45kakoncshczid.onion.

Live page: https://holoio.app/downloads

- Site Tor onion mirror: `http://ngdvblcxyxatwwm453lijliu6kt5lekfieoil6qx6a45kakoncshczid.onion/` (verified HTTP 200 via Tor SOCKS; `/run/`, `/whitepaper/`, `/downloads/` 200)
- Tor downloads mirror: `http://inx57hht3cakte4ym427ob2d5zwswen72hjahjquthvymonzvgf6lzad.onion/`
- Tor onion manifest: `http://inx57hht3cakte4ym427ob2d5zwswen72hjahjquthvymonzvgf6lzad.onion/downloads_manifest.json`
- Goal: torrent and Tor mirror are primary; GitHub release is fallback.
- GitHub release: https://github.com/staccDOTsol/holoio/releases/tag/holoio-ladder-20261217 (114 assets)

## What is published

- `site/src/pages/Downloads.tsx` live page with artifact table, desktop clients, SDK packages, magnet/torrent, sharded manifests, Tor onion links, GitHub fallback.
- `desktop/holoio_desktop.py` Tkinter desktop client and CLI; packaged for macOS/Linux/Windows in release assets.
- 28 release artifacts sharded into 16 MiB pieces with SHA-256 shard manifests (`manifests/<name>.shards.json`).
- 56 torrents: single-file torrent per artifact (GitHub web seed) and sharded multi-file torrent per artifact.
- Seedbox on lt-1 (`holoio-torrent-seed.service`, Transmission 4.0.5) seeds all 56 torrents; 2.52 GB verified 100%.
- Static HTTP service on lt-1 (`holoio-downloads-http.service`, 127.0.0.1:8099) behind Tor hidden service (`tor@default.service`) serving `/var/www/holoio-downloads`.
- Node script `scripts/prepare_downloads_node.py` recreates the mirror/shard/torrent bundle.
- Spec missing-item audit: `results/spec_missing_audit.md` (53 partial/miss items classified).
- M08/M18 evidence: `results/pod_cost_ledger.json`, `results/server_key_audit.json`.

## Verification

- Onion fetch via Tor SOCKS: HTTP 200, 75,158 bytes, 3.77 s.
- Site UAT: 1518/1518 checks passed before deploy.
- Site deployed live: holoio.app version `2d7dad28-252f-4959-862f-a3479a3f817b`; all 9 routes show privacy-first/abliterated-first/no-operator pitch + meta and onion links.
- Site onion mirror: `holoio-site-http.service` on lt-1 (127.0.0.1:8098) + Tor hidden service `ngdvblcxyxatwwm453lijliu6kt5lekfieoil6qx6a45kakoncshczid.onion`, verified via Tor SOCKS HTTP 200 (home 8880 bytes, run/whitepaper/downloads 200).
- Tor, download HTTP, and torrent seed services active, tor@default enabled for boot.
