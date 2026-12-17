# Grok Bot / OpenZoo HEAD & Release Inventory

Snapshot date: 2026-12-17. Source of releases: GitHub API
`GET https://api.github.com/repos/staccDOTsol/openzoo/releases?per_page=100`,
saved in full to `results/grokbot_releases.json`.

## Repository HEAD (cloned)

- Repo: `https://github.com/staccDOTsol/openzoo` (default branch `main`)
- Local clone: `openzoo-src`
- HEAD commit: `c6092e906e452273cf30c1d75ca480d1fe3159cb`
- HEAD date: `2026-12-17T00:02:29-04:00` — "Add FullStacc Radio hero + live player link"
- `package.json` version at HEAD: `0.51.29` (`package-lock.json` root still says `0.51.23`)
- npm live (`npm view openzoo version dist-tags --json`): `0.51.32`, dist-tags `{"latest":"0.51.32"}`
- `npm pack openzoo@latest`: `artifacts/openzoo-0.51.32.tgz`, 701,232 bytes,
  sha256 `535e475e0a87076ff87a23706dcb5c6a0070518b18d2dc2338db55700e0cca4c`,
  104 files, `bin.openzoo = bin/openzoo.js`, version `0.51.32`.
  The npm tarball contains `lib/aichat-proxy.js` and `lib/holos-rpc.js`, which
  are absent at GitHub HEAD; npm is ahead of HEAD.
- Registry `latest` JSON saved to `artifacts/openzoo_registry_latest.json`
  (registry shasum `52626e151fef693fade24fc8057f8a7453cdc041`).

## Release families

- 36 published GitHub releases, 284 assets total, all `prerelease=false`, `draft=false`.
- Release timestamps are 2026-09-03 .. 2026-09-11; none are newer than HEAD.
- Latest per family:
  - `grokbot-v0.36.0` — official vendor "sand" builds re-hosted multiarch (6 assets)
  - `openzoo-bot-v1.3.27` — Electron wrapper bundling Node + openzoo sidecar (7 assets)
  - `launcher-v1.1.13` — OpenZoo Launcher installers (12 assets)
  - `omarchymax-win-v0.1.5` — Omarchy Max Windows (14 assets)
  - `omarchymax-mac-v0.1.13` — Omarchy Max macOS (2 assets)
  - **No `grokui-v*` tags or releases.** `grokui-app/package.json` is `1.5.97`,
    but nothing was published on GitHub. The workflows exist
    (`.github/workflows/grokui-{macos,windows,linux}.yml`) and expect `grokui-v*` tags.
- Separate repos checked: `staccDOTsol/grokui`, `staccDOTsol/grokbot`,
  `staccDOTsol/aichat`, `staccDOTsol/aichat-fyi`, `staccDOTsol/openzoo-site`
  all return HTTP 404. Only `staccDOTsol/openzoo` exists for these surfaces.
- Tags without a matching release (API page 1, 100 tags): `launcher-v1.0.0`,
  `launcher-v1.1.11`, `omarchymax-mac-v0.1.0/1/2`, `omarchymax-win-v0.1.0/1`,
  `v0.49.9`.
- HEAD package versions vs release tags: `grokbot-app` `1.0.0` vs
  `openzoo-bot-v1.3.27`; `launcher` `1.1.0` vs `launcher-v1.1.13` (the workflows
  derive the app version from the tag at build time, so the checked-in version lags).

## All releases (tag, published_at, name, assets, total bytes)

| tag_name | published_at | name | assets | total_bytes |
|---|---|---|---:|---:|
| launcher-v1.1.13 | 2026-09-11T00:36:44Z | OpenZoo Launcher 1.1.13 | 12 | 1440702203 |
| launcher-v1.1.12 | 2026-09-10T13:51:31Z | OpenZoo Launcher 1.1.12 | 12 | 1440710453 |
| omarchymax-win-v0.1.5 | 2026-09-09T15:01:01Z | Omarchy Max (Windows) v0.1.5 | 14 | 2338528387 |
| omarchymax-win-v0.1.4 | 2026-09-09T12:05:41Z | Omarchy Max (Windows) v0.1.4 | 14 | 2338544424 |
| omarchymax-mac-v0.1.13 | 2026-09-09T16:17:05Z | Omarchy Max (macOS) v0.1.13 | 2 | 1418969877 |
| launcher-v1.1.9 | 2026-09-09T22:27:15Z | OpenZoo Launcher 1.1.9 | 4 | 491168769 |
| launcher-v1.1.8 | 2026-09-09T22:14:09Z | OpenZoo Launcher 1.1.8 | 12 | 1440704849 |
| launcher-v1.1.7 | 2026-09-09T22:09:06Z | OpenZoo Launcher 1.1.7 | 12 | 1440672234 |
| launcher-v1.1.6 | 2026-09-09T22:04:03Z | OpenZoo Launcher 1.1.6 | 12 | 1440682843 |
| launcher-v1.1.5 | 2026-09-09T21:59:57Z | OpenZoo Launcher 1.1.5 | 4 | 491152406 |
| launcher-v1.1.4 | 2026-09-09T19:39:35Z | OpenZoo Launcher 1.1.4 | 12 | 1440648170 |
| launcher-v1.1.3 | 2026-09-09T19:36:58Z | OpenZoo Launcher 1.1.3 | 4 | 491144082 |
| launcher-v1.1.2 | 2026-09-09T19:33:13Z | OpenZoo Launcher 1.1.2 | 6 | 692417703 |
| launcher-v1.1.10 | 2026-09-09T22:27:49Z | OpenZoo Launcher 1.1.10 | 12 | 1440723089 |
| launcher-v1.1.1 | 2026-09-09T19:23:51Z | OpenZoo Launcher 1.1.1 | 10 | 1156228152 |
| launcher-v1.1.0 | 2026-09-09T19:17:42Z | OpenZoo Launcher 1.1.0 | 10 | 1156178410 |
| launcher-v1.0.4 | 2026-09-09T18:31:44Z | OpenZoo Launcher 1.0.4 | 12 | 1440587598 |
| launcher-v1.0.3 | 2026-09-09T18:28:29Z | OpenZoo Launcher 1.0.3 | 4 | 491124078 |
| launcher-v1.0.2 | 2026-09-09T18:26:16Z | OpenZoo Launcher 1.0.2 | 6 | 692388375 |
| launcher-v1.0.1 | 2026-09-09T18:24:02Z | OpenZoo Launcher 1.0.1 | 4 | 491123926 |
| openzoo-bot-v1.3.27 | 2026-09-04T14:30:08Z | OpenZoo Bot v1.3.27 | 7 | 1860662696 |
| openzoo-bot-v1.3.26 | 2026-09-03T19:19:58Z | OpenZoo Bot v1.3.26 | 7 | 1861107552 |
| openzoo-bot-v1.3.25 | 2026-09-03T17:53:42Z | OpenZoo Bot v1.3.25 | 7 | 1860830325 |
| openzoo-bot-v1.3.24 | 2026-09-03T17:46:51Z | OpenZoo Bot v1.3.24 | 7 | 1860679590 |
| openzoo-bot-v1.3.23 | 2026-09-03T17:37:19Z | OpenZoo Bot v1.3.23 | 7 | 1861006644 |
| openzoo-bot-v1.3.22 | 2026-09-03T17:24:49Z | OpenZoo Bot v1.3.22 | 7 | 1861057112 |
| openzoo-bot-v1.3.21 | 2026-09-03T17:10:46Z | OpenZoo Bot v1.3.21 | 7 | 1861029030 |
| openzoo-bot-v1.3.20 | 2026-09-03T17:04:04Z | OpenZoo Bot v1.3.20 | 7 | 1860799071 |
| openzoo-bot-v1.3.19 | 2026-09-03T16:55:49Z | OpenZoo Bot v1.3.19 | 7 | 1860731569 |
| openzoo-bot-v1.3.18 | 2026-09-03T15:27:14Z | OpenZoo Bot v1.3.18 | 7 | 1861042393 |
| openzoo-bot-v1.3.17 | 2026-09-03T13:13:00Z | OpenZoo Bot v1.3.17 | 7 | 1861165427 |
| openzoo-bot-v1.3.16 | 2026-09-03T13:07:43Z | OpenZoo Bot v1.3.16 | 7 | 1861075963 |
| openzoo-bot-v1.3.15 | 2026-09-03T12:51:21Z | OpenZoo Bot v1.3.15 | 7 | 1861107470 |
| openzoo-bot-v1.3.14 | 2026-09-03T12:38:30Z | OpenZoo Bot v1.3.14 | 7 | 1861023928 |
| openzoo-bot-v1.3.13 | 2026-09-03T12:44:42Z | OpenZoo Bot v1.3.13 | 2 | 893358818 |
| grokbot-v0.36.0 | 2026-09-03T08:32:48Z | Grok Bot 0.36.0 (multiarch) | 6 | 752774368 |

(The full asset-level metadata for every release — `name`, `size`, `digest`,
`browser_download_url`, `content_type`, timestamps — is in
`results/grokbot_releases.json`.)

## Latest release assets per family (name, size bytes, digest)

### `grokbot-v0.36.0` (2026-09-03T08:32:48Z)

| Asset | Size (bytes) | Digest |
|---|---:|---|
| Grok_Bot_0.36.0_darwin-arm64.zip | 127422083 | sha256:c7f22271eac063b633b365f350a589f185fb64e7a49b02aff247c73123623f7c |
| Grok_Bot_0.36.0_darwin-x64.zip | 135810716 | sha256:77a855de1d3ba20ad6d9aeac7c488d519e9841e85dbd037994977699f8673ec2 |
| Grok_Bot_0.36.0_linux-arm64.AppImage | 132371337 | sha256:72e9371432570d49b66f7e2cd14ed5fd2e29e1e9feb04e2ee59d4d72ddb12375 |
| Grok_Bot_0.36.0_linux-x64.AppImage | 131628000 | sha256:59b6d8231e1aea7887feb4ce1a9b70129d24a35c0848c5d968fe4b05758f31b3 |
| Grok_Bot_0.36.0_win-arm64.exe | 110154952 | sha256:97ed3d0734eed90797efae0a8bf25d9599fa80814da691c062a7db9419f73f45 |
| Grok_Bot_0.36.0_win-x64.exe | 115387280 | sha256:01b6c8810f168fdc0ca9701a4add9c26ff3d9a9ca800729f5c7cd412f5d31122 |

### `openzoo-bot-v1.3.27` (2026-09-04T14:30:08Z)

| Asset | Size (bytes) | Digest |
|---|---:|---|
| openzoo-bot-1.3.27-arm64.AppImage | 199114997 | sha256:438e3641dda189d32e1710fb0c8d8d06fd9a1ec67fecf4525b003985a0dca80c |
| openzoo-bot-1.3.27-arm64.dmg | 443164512 | sha256:8f6f8343bd327de66cd442331e9858f81022cfac1bbf7691b39773d969ea5a28 |
| openzoo-bot-1.3.27-arm64.exe | 144471416 | sha256:f55a23b7bf1f341a3cc2923f0cb9408f05af36ff5733c7e66cfdc3c853f10cf8 |
| openzoo-bot-1.3.27-x64.dmg | 450108407 | sha256:9ff0c6f14f1788062800c524163984fb111087cff45fed66f5acdbb7b8b3dcb5 |
| openzoo-bot-1.3.27-x64.exe | 140641592 | sha256:87e197ff80de06ef82b176ad549f51820d1dce3bf9ebe9e9208550cb2c7a2882 |
| openzoo-bot-1.3.27-x86_64.AppImage | 198792889 | sha256:1d19fb27d00e4788cacb9975894eff3c4b716bd23ac84c4f353fd577055ded91 |
| openzoo-bot-1.3.27.exe | 284368883 | sha256:c55ccb485e797b7d846606e60c0b0458a8472856f3518bce86497b1ef7c03bb3 |

### `launcher-v1.1.13` (2026-09-11T00:36:44Z)

| Asset | Size (bytes) | Digest |
|---|---:|---|
| OpenZoo-Launcher-1.1.13-linux-arm64.AppImage | 224990857 | sha256:78d836a2d824acd7b9d594ccfb8fc93bf06443b56d5c004a7e2d9655f14bdffb |
| OpenZoo-Launcher-1.1.13-linux-x86_64.AppImage | 266177789 | sha256:34a4b5b4cf835824d10f6c7cf8daeb9aced5f58041edf3fd0005b355d40df335 |
| OpenZoo-Launcher-1.1.13-mac-arm64.dmg | 273109897 | sha256:100474dd7636e2bca4710e79fe70e8dca7dcfd33dd458cd40eb41933e06386b2 |
| OpenZoo-Launcher-1.1.13-mac-x64.dmg | 284402362 | sha256:eb038fd7d459c175cad546bb6005eabe155507aa95063eb580f8df5300a890d4 |
| OpenZoo-Launcher-1.1.13-win-arm64.exe | 190734636 | sha256:30898711b137689100db68a0275a8414a643099b98194e5abfff29384483edd9 |
| OpenZoo-Launcher-1.1.13-win-x64.exe | 201286027 | sha256:ae8d1f9bbff31251065523d9dca4187a5208b5067537df2a7fc515ba78ce8537 |
| SHA256SUMS-linux-arm64.txt | 111 | sha256:cab8df5b60e5cf3e966a16ec89dc2bc0585766d8c167002a5c9724ef6986c4fe |
| SHA256SUMS-linux-x64.txt | 112 | sha256:590a758425056261bc7d33a24b04075939bf5464e95f33905023e6edebe58b4b |
| SHA256SUMS-mac-arm64.txt | 104 | sha256:01eb5d36dba8788576ad24005fc13bf37fb9cc3b7ffd3d8e93437057df0f5861 |
| SHA256SUMS-mac-x64.txt | 102 | sha256:988f02c8d9086e78c0937fa2c11acbb81c3437a98059367a906b35fab8c72219 |
| SHA256SUMS-win-arm64.txt | 104 | sha256:4748ea16d50d4e6c64987091434311ce2e20599d75e7712e7ac431f5ae6a814f |
| SHA256SUMS-win-x64.txt | 102 | sha256:4009dad0cc93b9bad6f4727fd44a7ff126febc0c8b2a31fec7bae0c0b9cb3736 |

### `omarchymax-win-v0.1.5` (2026-09-09T15:01:01Z)

| Asset | Size (bytes) | Digest |
|---|---:|---|
| build-spec.json | 6452 | sha256:625d23100515bd2073d85ffaf9039bf1e941affc218b241573faa30cb27ed378 |
| guest-manifest.json | 3129 | sha256:16eb14cebe007be9a122cb08db6a9dd85709ef5abd73ddac0fb7fbf4b17ec4fc |
| initramfs-linux.img | 52074842 | sha256:f6fdb5fa41450bee927de01ff25f28f47148fc24c82d182f86623b7a869b3c43 |
| LICENSE.omarchy | 1063 | sha256:717ba1949502290f8e47688ae2e323acd06c8ca47aec9f7596b15f678c1af4a2 |
| packages.lock.txt | 12646 | sha256:4bf462a59b557e150889f414f7caaa0b6407b71a63b65a8fbc62fa88821adc7d |
| provenance.json | 3721 | sha256:efedd8a944913f97e2651b4d9d7258d4bc37330af516f22c84119834d35cd86b |
| rootfs.ext4.zst | 1947176730 | sha256:85a3d2fbf2c5a928ec82d5c26580f1515f62db39e94cf8016daf5e5fdb748c37 |
| runtime.lock.json | 544 | sha256:f1f063d43906845b86c8d04c5bd9a4a9098ff6aa8d9601525e0af7cf0af37c11 |
| SHA256SUMS | 932 | sha256:5ad9eb888ac30d76391dfdcd2651f90ebe08f5f00e11c6e27d454e62e2e041db |
| TryOmarchy.exe | 8586752 | sha256:5f08479927eb61d71a4dc687d92d78685f0763ceb94ff3d94bf7d25cb3e69bcc |
| TryOmarchy.exe.sha256 | 81 | sha256:fab4398c76d209c17da849e8bb65d292ed3dc88d60623a7e08ac50e04655e3e7 |
| vmlinuz-linux | 17232384 | sha256:ffcb6e464b3d4c4182fac41be54e7c6ec4487eabd73a0d2133756cbb38d3a85f |
| winq-emu-alpha10-portable.zip | 83400165 | sha256:e8d0bef993f27bc4caad507ee9da4f310073c14a92baac56ceb6ef111d801e3c |
| winq-emu-alpha10-source.zip | 230028946 | sha256:d29d9cacc367429561e24fe0079c95a2296709e13d6cfc9f06744b1e41fbfbfe |

### `omarchymax-mac-v0.1.13` (2026-09-09T16:17:05Z)

| Asset | Size (bytes) | Digest |
|---|---:|---|
| TryOmarchy.dmg | 1418969791 | sha256:d63df1901707b10d011c68d7e89e7d6c9f435da1b9b181fd1ec87f28417c3d4b |
| TryOmarchy.dmg.sha256 | 86 | sha256:f8da01a187470ac9369259368d8992ea3cc249b89f8d0b5fdf4308863cfb26eb |

## Downloaded artifacts and checksums

All artifacts are in `artifacts/`; every file's SHA-256 is in
`artifacts/CHECKSUMS.sha256` (26 files excluding the checksum file, 331,363,905 bytes).

Large files (2 total, both Linux AppImages under the 250 MB cap, SHA-256 verified
against the GitHub release digest):

| File | Release | Size (bytes) | SHA-256 | Matches digest |
|---|---|---:|---|---|
| `Grok_Bot_0.36.0_linux-x64.AppImage` | grokbot-v0.36.0 | 131,628,000 | `59b6d8231e1aea7887feb4ce1a9b70129d24a35c0848c5d968fe4b05758f31b3` | yes |
| `openzoo-bot-1.3.27-x86_64.AppImage` | openzoo-bot-v1.3.27 | 198,792,889 | `1d19fb27d00e4788cacb9975894eff3c4b716bd23ac84c4f353fd577055ded91` | yes |

Small assets downloaded:
- npm tarball: `openzoo-0.51.32.tgz` (701,232 bytes, sha256 `535e475e...`)
- `openzoo_registry_latest.json` (live `https://registry.npmjs.org/openzoo/latest`)
- Launcher `launcher-v1.1.13` SHA256SUMS files (6 small text assets)
- Omarchy Max metadata for latest win/mac (`build-spec.json`, `guest-manifest.json`,
  `provenance.json`, `runtime.lock.json`, `SHA256SUMS`, `TryOmarchy.{exe,dmg}.sha256`)
- Release notes bodies for the five latest family releases
- Live aichat.fyi snapshots: `aichat_fyi_index_snapshot_20261217.html`,
  `aichat_fyi_llms_snapshot_20261217.txt`, `aichat_fyi_openapi_snapshot_20261217.json`,
  `aichat_fyi_x402_snapshot_20261217.json`

Not downloaded (and why):
- Launcher latest Linux x64 AppImage 266,177,789 bytes > 250 MB cap; mac DMGs
  273-284 MB and win EXEs 190-201 MB skipped (over cap or non-Linux; 2 large files already kept).
- OpenZoo Bot mac DMGs 443-450 MB, win EXEs 140-284 MB skipped (over cap/not needed;
  release digests recorded above and in JSON).
- Grok Bot darwin zips 127-136 MB and win EXEs 110-115 MB skipped (kept one Linux
  AppImage for the family; digests recorded above).
- Omarchy Max `rootfs.ext4.zst` 1.95 GB, `TryOmarchy.dmg` 1.42 GB, `winq-emu` zips
  83 MB / 230 MB, `initramfs` 52 MB — outside the requested FE/desktop surfaces or
  over cap; only small metadata downloaded.
- No `latest.yml` / `latest-mac.yml` assets exist in any of the 36 releases.

Honest limitations:
- Release artifacts are from 2026-09-03..11 and predate HEAD (2026-12-17);
  re-hosted `grokbot-v0.36.0` is the stock vendor build pipeline output, not a
  current HEAD build. `openzoo-bot`/`grokui-app` installers were not rebuilt here.
- `grokui-v*` has no release/tag despite the workflow files; nothing to download.
- No traffic interception/MITM/hijack recipe is used or recommended for official
  Grok Bot/xAI; `grokbot-desktop/` is a standalone alternative UI loading
  `https://aichat.fyi` as-is.
