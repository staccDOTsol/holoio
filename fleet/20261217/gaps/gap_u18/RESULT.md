# RESULT — U18 (Minimum baked seed / tool invention / online fetch-build)

**Item:** U18 | section 21 | priority med
**Proposed status:** **pass** (local release-artifact + live-endpoint evidence; not a live deployment)

## Justification
All claims in U18 are now exercised with reproducible evidence, not just code inspection:
1. Released v0.2.0 rootfs (`amd64-rootfs.tar.gz`, sha256 verified against upstream `SHA256SUMS.release`) boots in a `--network none` container with `default_tools: 13`, user `ai` uid 1000, valid boot cairn, signed `hr1` turn receipt. Published release container serial log also re-summarizes `all_checks_true=true` and now asserts `banner_default_tools_13`.
2. The agent executes its own fenced `sh` blocks: the **real baked HoloIO Qwen3.5-0.8B abliterated v3 model** in the released container emitted a fenced `sh` block that created `/home/ai/workspace/tools/hello`, `chmod +x`, ran it, and the agent emitted `HOLOIO_USERLAND_TOOL` (exit 0, output `hello-from-invented-tool`) plus `HOLOIO_USERLAND_TOOL_INVENTED` with `size=40`, `sha256=581adb13ff83e93693ad58eaad1d01efecb1f3ffba9c3aa0b3e6b6e22411ef36`. The hash was independently re-computed from the file copied out of the container.
3. Tool invention was also exercised deterministically (stub `llama-completion`, clearly marked test instrumentation) offline and online:
   - Offline invention path: same hash, tool executed in uid-1002 compartment.
   - Online fetch/build path (live network): `fetch https://raw.githubusercontent.com/staccDOTsol/holoio-userland/main/rootfs/tools/clock /home/ai/workspace/tools/fetched_clock`, `chmod +x`, execution returned live JSON clock output; emitted `HOLOIO_USERLAND_TOOL_INVENTED` `size=552`, `sha256=8807500e494fb5cb2b92a0381040d9bc9656b73df49fa93574d9917d0d7b3c3d`, independently matching copied file sha256.
4. README and SPEC text typo fixed (`12 baked` → `13 baked`); tests assert no `12 baked` remains. CI now runs the unit tests and builds an offline deterministic tool-invention E2E artifact.

## Files changed (in `userland-src/` clone of `staccDOTsol/holoio-userland` @ `bed389a3`)
- `README.md` — 13-tool typo fix; added tool-seed/invention test commands.
- `SPEC.md` — 13-tool typo fix; added acceptance item 7 (13 tools, fenced sh, hashed invented tools, online fetch).
- `rootfs/tools/tool` — honor optional `HOLOIO_TOOLS_DIR` (default unchanged `/opt/holoio/tools`) for testability.
- `scripts/e2e_summary.py` — verify `default_tools == 13`, tool cmd/output hashes, invented-event path/size/sha256, turn receipt tool count consistency, turn invented hashes/events match, optional `--require-invented`, `--online`.
- `scripts/e2e_tools_test.sh` **new** — reproducible container E2E for offline invention, online live fetch, and optional real baked-model invention; copies invented files out of container and independently checks sha256.
- `tests/test_seed_tools.py` **new** — 12 unittest cases: exact 13 tool names/executable/shebangs, each baked tool behavior offline, `model` wrapper stub, fenced-sh invention + hash + signature, optional live-net fetch test.
- `.github/workflows/ci.yml` — run `python3 -m unittest discover -s tests -v`.
- `.github/workflows/build.yml` — run deterministic tool-invention E2E on built image and upload `dist/tools_e2e/*`.
- `.gitignore` — allow `results/v0.2.0/seed_tools_e2e_*.log`.
- `results/v0.2.0/seed_tools_e2e_{offline,online_fetch,real_model}.{json,log}` **new** — evidence artifacts.
- Patch file at worker root: `userland-u18.patch` (853 lines, staged diff of the above).

## Commands run / evidence (worker root `/root/holoio-swarm/workers/gap_u18`)
- Release fetch + sha check: downloaded v0.2.0 `amd64-rootfs.tar.gz`, verified `ed74d08739db8d1e3eb0c19c648a50c7b6436d89408db59f3b5dcd2ac9d4158d` matches `release/SHA256SUMS.release`.
- `podman import release/amd64-rootfs.tar.gz localhost/holoio-userland:u18-release`
- Offline baseline release boot: `podman create --network none -e HOLOIO_ONESHOT=1 --entrypoint /init ... && podman start -a`
  → `evidence/release_baseline_offline.log`, `evidence/release_baseline_summary.json` (`all_checks_true=true`, `default_tools=13`, `invented_tools=0`).
- Published release serial log re-check: `python3 userland-src/scripts/e2e_summary.py --log release/amd64-e2e_container_serial.log --out evidence/release_published_serial_summary.json`
  → `all_checks_true=true`, `banner_default_tools_13=true`.
- Unit tests default: `cd userland-src && python3 -m unittest discover -s tests -v` → **12 ran, 11 ok, 1 skipped** (live-net test), log `evidence/unit_tests_default.log`.
- Unit tests live net: `HOLOIO_LIVE_NET=1 python3 -m unittest discover -s tests -v` → **12 ran, 12 ok, 0 skipped**, log `evidence/unit_tests_live.log`.
- Full release-image E2E: `scripts/e2e_tools_test.sh localhost/holoio-userland:u18-release ../evidence/e2e_tools --online --real-model` → **3/3 cases OK**:
  - offline stub invention `581adb13…`, size 40
  - online live fetch `8807500e…`, size 552
  - real baked model invention `581adb13…`, size 40
  - logs/JSON in `evidence/e2e_tools/`, run log `evidence/e2e_tools_run.log`.
- Receipt re-verify on real-model log: `python3 userland-src/scripts/verify_receipt.py --log evidence/e2e_tools/real_model.log` → rc 0, `evidence/real_model_receipt_verify.json`.
- Machine summary: `evidence/u18_summary.json`.
- Baseline stock boot task real-model tests (`evidence/real_model_steer_invent*.log`, `real_model_fenced_sh.log`) kept for honesty: open-ended steering did not spontaneously emit a tool block; an explicit short boot task did emit fenced sh and created the hashed tool.

## Live vs local/sim distinction
- **Live public endpoint:** `https://raw.githubusercontent.com/staccDOTsol/holoio-userland/main/rootfs/tools/clock` fetched online inside the release container (`evidence/e2e_tools/fetch_online.log`).
- **Real local inference on released artifacts:** released rootfs tar + pinned Qwen3.5-0.8B abliterated Q4_K_M model + compiled `llama-completion`, run in local Podman with `--network none` (`evidence/e2e_tools/real_model.log`). This is local container execution of the released image, **not** a live network deployment.
- **Sim/stub:** `evidence/stubs/llama_*` and `scripts/e2e_tools_test.sh` deterministic cases replace `llama-completion` with a fixed fenced-sh output; they test agent/tool plumbing, not model inference, and are labeled as such in logs/script.
- No `live_deployed=true` claim; no remote deploy performed.

## Remaining gap / honest limitations
- Stock open-ended boot task still yielded `invented_tools=0` with the 0.8B model; real-model invention evidence uses a short explicit mounted `boot.task` prompt (deterministic greedy temp 0). Spontaneous model invention quality remains model-dependent.
- Online "build more" tested as live fetch + chmod + execute of an executable tool; compiling from source in the minimal image was not tested (no compiler toolchain baked by design).
- Evidence is self-run/local against public release artifacts and a live public URL; no outside/non-operator verifier or fresh release upload containing these commits (changes exist locally + `userland-u18.patch`, not pushed to GitHub).
