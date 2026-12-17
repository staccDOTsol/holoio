# RESULT — gap_u02 / U02

## Item
- **ID:** U02 (SPEC_HOLOIO.md section 21)
- **Title:** Abliterated-only invariant: build fails unless `/etc/holoio/model.json` declares `abliterated:true` and model matches pinned sha256/source repo/revision/license; non-abliterated rejected
- **Proposed status:** **pass** (local build-gate evidence; `live_deployed=false`)
- **Why:** Closed the prior gap ("negative build rejection for a non-abliterated manifest was not executed"). The invariant is now enforced by a single shared gate (`scripts/check_model_manifest.py`) used by the Dockerfile `gate`/`model`/`rootfs` stages, `build_remote.sh`, `build_variant_iso.sh`, `ci_build_artifacts.sh`, CI workflows, and the runtime agent. The real Dockerfile `gate` stage was executed with `podman` for one positive and 15 negative cases, including non-abliterated manifests (`abliterated: false`, missing, string `"true"`, integer `1`) and tampered sha256/repo/revision/license/model_url/ABLITERATED build args; every negative build failed closed and the positive build emitted `/etc/holoio/model.json` with `abliterated: true` and all pinned fields matching. `ci_build_artifacts.sh` and `build_remote.sh` were also executed against a non-abliterated manifest and rejected before any heavy build work.

## Files changed / added

### Main repo (worker cwd)
- `scripts/conformance_u02_abliterated_only.py` — new reproducible conformance runner (direct gate cases, real `podman` Dockerfile `gate` stage positives/negatives, orchestration-entrypoint negatives, release E2E positive check).
- `results/u02_abliterated_only_conformance.json` — machine-readable evidence output, `all_checks_true: true`.
- `results/u02/holoio-userland-u02.patch` — full patch of the userland changes below (13 files, 763 insertions / 57 deletions; not pushed upstream).
- `spec_reindex.py` — U02 entry updated to `pass` with new evidence/gap.
- `spec_reindex.json` — U02 item status/evidence/gap updated; counts updated to 233 pass / 54 partial / 23 miss / 3 blocked (high priority 58/31/14/2).
- `RESULT.md` — this file.

### Userland repo clone (`holoio-userland/`, local patch, not pushed)
- `scripts/check_model_manifest.py` — new shared abliterated-only gate (`base` and `built` subcommands). Rejects non-boolean `abliterated`, missing/invalid pinned fields, model sha256/size mismatch, pinned-manifest mismatch, build-arg mismatch, and emitted `/etc/holoio/model.json` mismatch.
- `Dockerfile` — new `gate` stage validates the base manifest and build args and emits `/gate/model.json`; `model` stage re-validates model bytes against the manifest; `rootfs` stage re-validates emitted `model.json` against the base manifest and actual model file before copying to `/etc/holoio/model.json`.
- `scripts/build_remote.sh` — reads/validates the pinned base manifest, canonical `source_repo`, emits and validates `model.json` via the gate.
- `scripts/build_variant_iso.sh` — validates emitted variant `model.json` + model bytes against pinned sha/repo/revision/license.
- `scripts/ci_build_artifacts.sh` — validates selected manifest (and pinned canonical manifest when different), passes real `ABLITERATED` value, validates exported rootfs `model.json` + model bytes.
- `.github/workflows/build.yml`, `.github/workflows/ci.yml`, `.github/workflows/multiarch.yml` — run the gate and unit tests.
- `agent/userland_agent.py` — runtime defense-in-depth: requires schema, strict `abliterated: true`, pinned non-empty base_id/source_repo/source_revision/license, 64-hex sha256, and actual model bytes hash.
- `tests/test_abliterated_gate.py` — 21 unittest cases (2 positive, 19 negative/tamper cases).
- `README.md`, `SPEC.md` — document the gate and tests.
- `.gitignore` — ignores `bases/selected.json` CI temporary manifest.

## Commands run
```bash
# 1) Gate unit tests (userland clone)
cd holoio-userland && python3 -m unittest discover -s tests -v
# -> Ran 21 tests ... OK

# 2) Full U02 conformance (includes real podman Dockerfile gate stage builds)
python3 scripts/conformance_u02_abliterated_only.py
# -> all_checks_true: true
# -> results/u02_abliterated_only_conformance.json

# 3) Syntax checks
bash -n scripts/build_remote.sh scripts/build_variant_iso.sh scripts/ci_build_artifacts.sh
python3 -m py_compile scripts/check_model_manifest.py agent/userland_agent.py tests/test_abliterated_gate.py
```
Representative real podman build commands executed by the conformance runner (each in a temp build context with the mutated manifest):
```bash
podman build --target gate -t holoio-u02-gate-positive:latest <ctx>
podman build --target gate -t holoio-u02-gate-abliterated-false:latest <ctx>       # rejected
podman build --target gate -t holoio-u02-gate-abliterated-string-true:latest <ctx> # rejected
podman build --target gate -t holoio-u02-gate-abliterated-missing:latest <ctx>   # rejected
podman build --target gate -t holoio-u02-gate-arg-abliterated-false:latest \
  --build-arg ABLITERATED=false <ctx>                                            # rejected
podman build --target gate -t holoio-u02-gate-arg-model-sha-mismatch:latest \
  --build-arg MODEL_SHA256=0000... <ctx>                                         # rejected
# plus source_repo / source_revision / license / model_url arg tampering and missing manifest fields
```

## Test counts / results
- Userland gate unit tests: **21/21 passed**.
- Direct gate-script cases: **13/13** expected outcomes (2 positive, 11 negative rejection).
- Real Dockerfile `gate` stage via podman: **16/16** expected outcomes (1 positive build + emitted `model.json` verified; 15 negative builds rejected: 9 manifest mutations + 6 build-arg tamperings).
- Orchestration rejection: **3/3** negatives (`ci_build_artifacts.sh` non-abliterated manifest, `ci_build_artifacts.sh` selected-manifest revision drift vs pinned manifest, `build_remote.sh` non-abliterated manifest).
- Existing release E2E positive evidence checked: **4/4** JSON files (`results/v0.2.0/e2e_boot_direct.json`, `e2e_boot_iso.json`, `e2e_container.json`, `e2e_installed_boot.json`) have `all_checks_true=true`, banner `abliterated=true`, banner `model_sha256=98329d119591b3932b8f7095e28be423690fd2c5e3c7a225d6a208747fc0e99b`.
- Overall conformance JSON: `all_checks_true: true`.

## Exact evidence paths
- `/root/holoio-swarm/workers/gap_u02/results/u02_abliterated_only_conformance.json`
- `/root/holoio-swarm/workers/gap_u02/results/u02/holoio-userland-u02.patch`
- `/root/holoio-swarm/workers/gap_u02/holoio-userland/scripts/check_model_manifest.py`
- `/root/holoio-swarm/workers/gap_u02/holoio-userland/tests/test_abliterated_gate.py`
- `/root/holoio-swarm/workers/gap_u02/holoio-userland/Dockerfile`
- `/root/holoio-swarm/workers/gap_u02/holoio-userland/results/v0.2.0/e2e_boot_direct.json` (and `e2e_boot_iso.json`, `e2e_container.json`, `e2e_installed_boot.json`)

## Live vs local / whether deployed
- **local_only / live_deployed=false.** No live deployment or release upload was performed. The negative build rejection was executed locally with `podman` against the real `Dockerfile` `gate` stage and the real build scripts. The existing positive release E2E JSON files are upstream first-party self-run artifacts from holoio-userland v0.2.0, inspected here, not re-run live.

## Remaining gap / honest limitations
- The userland changes live in the local clone `/root/holoio-swarm/workers/gap_u02/holoio-userland` and in `results/u02/holoio-userland-u02.patch`; they have **not been pushed** to `github.com/staccDOTsol/holoio-userland` (no GitHub credentials/gh CLI in this worker). Until that patch is applied upstream, upstream main/release still reflects the prior less-strict gate.
- A full patched Docker image / ISO rebuild (llama.cpp build + 534 MB GGUF download) was **not** re-run in this worker; only the real Dockerfile `gate` stage was built via podman, plus the negative orchestration paths of `ci_build_artifacts.sh` / `build_remote.sh`. The full positive image/ISO E2E remains the upstream v0.2.0 release evidence.
- Gate validation itself is self-run/local; no outside verifier was involved.
