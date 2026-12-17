# RESULT — gap_u10 (U10)

## Item
- **ID:** U10 | section 21 | priority med
- **Title:** Reproducible artifacts: Docker/OCI multiarch image, Alpine linux-virt kernel, custom initramfs, GRUB ISO, rootfs tarball, SHA256SUMS, E2E JSON; rebuild on every upstream push via GitHub Actions
- **Proposed status:** **pass** (with documented release-hygiene caveat; no deployment/write performed)
- **Baseline status:** partial (gap: multiarch/arm64 GHCR manifests and automatic rebuild-on-push not independently verified)

## Justification (live verified, not simulated)
1. **OCI multiarch image (live GHCR anonymous pull):** `ghcr.io/staccdotsol/holoio-userland` tags `holoio-qwen3.5-0.8b-abliterated-v3`, `qwen3.5-0.8b-abliterated`, `latest`, `edge`, `v0.2.0`, `v0.2.0-q4_0`, `v0.2.0-q5_k_m`, `v0.2.0-q8_0` all resolve to OCI image indexes with both `linux/amd64` and `linux/arm64` manifests. Per-arch tags match index child digests. Configs: arch/os correct, Entrypoint `["/init"]`, Alpine 3.20.10 base, 16 layers (~607.6MB amd64 / ~604.4MB arm64), history has pinned model sha `98329d...` + `ABLITERATED=true`.
2. **Release artifacts (live GitHub release, full byte download):** all 35 `v0.2.0` assets downloaded and streamed SHA-256; every size/digest matched GitHub API digest. Verified: GRUB ISO 612,814,848 B (El Torito, `/boot/grub/grub.cfg`, `/boot/vmlinuz-virt`, `/boot/initramfs.cpio.gz`, `/efi/boot/bootx64.efi`), arm64 ISO 602,875,904 B, custom initramfs 590,023,775 B (`/init`, `/etc/holoio/model.json`, `/models/model.gguf`, 13 tools), rootfs.tar.gz 585,262,473 B, vmlinuz-virt 10,867,712 B (`6.6.142-0-virt ... #1-Alpine SMP PREEMPT_DYNAMIC` bzImage), GGUF 534,707,328 B, E2E JSONs all `all_checks_true=true` 15/15 (install JSON `install_ok=true`). Variant releases `v0.2.0-q4_0/q5_k_m/q8_0`, `v0.1.0`, `edge` have required amd64+arm64 asset families and checksum bindings.
3. **SHA256SUMS:** `amd64-SHA256SUMS`, `arm64-SHA256SUMS`, `SHA256SUMS.release` bind to actual asset digests. Caveat: legacy top-level `v0.2.0` `SHA256SUMS` has one stale ISO line (`73d49b89...` vs actual/canonical `993c4447...`) due release asset replacement; other 4 lines match. Recorded in verifier warnings, not hidden.
4. **GitHub Actions rebuild-on-push (live API):** `build.yml`, `multiarch.yml`, `ci.yml`, `gpu.yml` all trigger on `push` to `main` and tags `v*`. Recent 12 push groups each triggered all four workflows. `v0.2.0` tag push `4d5870945dcb`: build success + multiarch success (ci success, gpu failure). Latest `main` push `bed389a33fc2`: `build-userland-artifacts` success; multiarch `image-core` amd64/arm64 + `manifest-core` success with GHCR `edge` updated; optional `image-extra` best-effort arches fail/armv7 lingering.

## Files changed / added (in worker cwd)
- Added `scripts/verify_u10_artifacts.py` — independent live verifier (GitHub releases/workflows/runs + GHCR OCI manifests/configs + full download SHA-256 streaming); writes JSON, exit 0 only if core checks pass.
- Added `tests/test_u10_artifacts.py` — 7 offline unit tests (checksum parser, OCI platform filtering/multiarch, release required asset families, push triggers, saved live artifact contract).
- Added `docs/U10_REPRODUCIBLE_ARTIFACTS.md` — evidence summary + reproduction commands + caveats.
- Added `results/u10/u10_verification.json` (main evidence), `verify_run.log`, `unit_tests.log`, `artifact_structure_checks.txt`, plus supporting live snapshots: `releases.json`, `actions_runs.json`, `workflow_{build,ci,multiarch,gpu}.yml`, `ghcr_tags.json`, `ghcr_index_v3.json`, checksum files/E2E JSONs, `vmlinuz-virt`.
- Changed `spec_reindex.py` U10 entry: status `partial` -> `pass`, updated evidence/gap.
- Changed `spec_reindex.json` U10 entry + recomputed counts: pass 233 / partial 54 / miss 23 / blocked 3 (hit_rate 0.7444, not_hit 80, high_priority 57/32/14/2).
- Added `RESULT.md` (this file).

## Commands run
- `curl` GETs to GitHub releases/commits/workflows/actions APIs, raw workflow files, GHCR token/tags/manifests/blobs.
- `/root/holoio/.venv/bin/python scripts/verify_u10_artifacts.py --full` -> 21/21 core checks true, rc=0 (downloaded 35 v0.2.0 assets, ~4.1GB streamed).
- `/root/holoio/.venv/bin/python -m unittest tests.test_u10_artifacts -v` -> 7 tests OK.
- `xorriso -indev ... -pvd_info -ls` on downloaded ISO; `gzip -dc initramfs | cpio -it`; `tar tzf rootfs.tar.gz`; `file` on ISO/vmlinuz; `sha256sum` on downloaded artifacts -> `results/u10/artifact_structure_checks.txt`.
- `python -m py_compile scripts/verify_u10_artifacts.py spec_reindex.py`.

## Test counts
- Live verifier checks: **21/21 true** (full download verified true); warnings: 1 (legacy top-level SHA256SUMS stale ISO line).
- Offline unit tests: **7/7 pass** (`tests/test_u10_artifacts.py`).
- Release assets: **35/35** v0.2.0 assets byte+digest verified; **8** GHCR multiarch tags verified; **5** E2E JSONs checked (4x 15/15 + install ok); **12** recent push groups checked for all 4 workflows.

## Exact evidence paths
- `results/u10/u10_verification.json` — structured 21-check evidence (release assets, checksum bindings, E2E summary, GHCR manifests/configs, workflows, Actions runs/jobs, warnings)
- `results/u10/artifact_structure_checks.txt` — ISO/GRUB/initramfs/rootfs structural inspection output
- `results/u10/verify_run.log` — full download + check output
- `results/u10/unit_tests.log` — unittest output
- `results/u10/releases.json`, `results/u10/actions_runs.json`, `results/u10/workflow_*.yml`, `results/u10/ghcr_*.json`
- `scripts/verify_u10_artifacts.py`, `tests/test_u10_artifacts.py`, `docs/U10_REPRODUCIBLE_ARTIFACTS.md`
- `spec_reindex.py` (U10), `spec_reindex.json` (U10 + counts)

## Remaining gap / honest limitations
- Legacy top-level `v0.2.0` `SHA256SUMS` asset has one stale ISO digest; canonical per-arch and `SHA256SUMS.release` are correct. Not fixed on remote (no writes performed).
- `gpu.yml` currently fails on all recent runs (GPU backend bundles; separate U25 hardware validation remains blocked).
- Extra-arch (beyond amd64/arm64) best-effort jobs fail; armv7 job was still `in_progress` at verification. Requirement only needs multiarch (amd64+arm64), which is verified.
- arm64 release artifacts checksum/structure verified only; not booted on arm64 hardware here. amd64 E2E is published self-run release JSON, not re-executed under KVM/container in this worker.
- No GitHub/GHCR writes or deployments; all verification is against live public endpoints + local tests (live API verified, no live_deployed claim for new code).

## Live vs local/sim
- **Live (public endpoints):** GitHub release assets download/digests, GHCR anonymous multiarch manifests/configs, GitHub Actions workflow files and run/job history, GitHub API asset digests. No auth beyond anonymous GHCR pull token.
- **Local:** verification script, unit tests, ISO/initramfs/rootfs structure inspection from downloaded artifacts.
- **Simulated:** none for U10 closing checks. No deployment claimed.
