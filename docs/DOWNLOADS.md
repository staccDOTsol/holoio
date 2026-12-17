# Downloads, Tor mirror, torrents, desktop clients

**Just use HoloIO.** One endpoint; the router picks the model and specialist, and every answer carries a signed receipt naming the model that gave it. Nobody has to work out what to run or who to pay.

Live page: https://holoio.app/downloads

- Tor hidden service mirror: `http://inx57hht3cakte4ym427ob2d5zwswen72hjahjquthvymonzvgf6lzad.onion/`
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
- Site UAT: 1509/1509 checks passed before deploy.
- Site deployed live: holoio.app version `95692027-de0c-4456-8886-8b93af0f7b72`.
- Tor, download HTTP, and torrent seed services active, tor@default enabled for boot.
