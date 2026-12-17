# gap_u20 — U20 result

**Item:** U20 — Compartments detail: agent/signer uid1000 key+receipts mode 700; tool compartment uid1002 over /run/holoio/tool.sock verified; Bubblewrap when namespaces allow; separate model subprocess
**Proposed status:** **pass**
**Mode:** local release-artifact verification (not live deployment; `live_deployed=false`)

## Justification

The exact gap was: release E2E JSON did not independently assert key/receipt mode 700 or tool.sock uid 1002, Bubblewrap namespace isolation was not exercised (release JSON shows fallback `uid-compartment`), and model subprocess separation was not measured.

I fetched the published `holoio-userland` v0.2.0 release JSONs, source, and verified `rootfs.tar.gz` (sha256 `48da637dbd6e38a2492f431995cec7d1d02a11b519052b995999845816ab179d` matches release `SHA256SUMS`), imported the rootfs into podman, and ran independent probes:

- **Signer uid 1000 key/receipts mode 700:** `/var/lib/holoio` = 0700 uid 1000; `ai.key` = 0600 uid 1000; `receipts.jsonl` 0644 inside 0700 dir; direct uid 1002 reads denied (`Permission denied`, KEYRC=1/RECRC=1) in both default and bwrap runs.
- **Tool compartment uid 1002 over `/run/holoio/tool.sock`:** socket is a Unix socket owned 1002:1002 mode 0666; `tool_runner.py` runs as uid 1002; a real uid 1000 socket client got `resp.uid=1002`, `id -u`/`id -g` = 1002/1002, cwd `/home/ai/workspace`; its attempts to read key/receipts were denied.
- **Bubblewrap when namespaces allow:** default podman disallows namespaces (shipped setuid bwrap fails `capset`), matching release E2E fallback `uid-compartment`. In `--privileged --network none` (namespaces allowed) the same shipped rootfs gives `sandbox_probe()==True`, banner `sandbox=bwrap`, forced tool block `sandbox=bwrap`, all six namespaces (`mnt,pid,user,net,ipc,uts`) differ from the agent, `/var/lib/holoio` is an empty hidden tmpfs, root is read-only, `/tmp` private, env cleared, network isolated (only `lo`, route lines=1).
- **Separate model subprocess:** real `llama-completion` observed as a distinct process. Default fallback: agent pid 60 -> llama pid 62 ppid 60 uid 1000. Privileged/bwrap: agent pid 2 -> bwrap pid 7/8 -> llama pid 10, with llama's `mnt,pid,user,net,ipc,uts` namespace inodes all different from the agent's.

**Result count:** `scripts/u20/verify_u20.py` = **51/51 checks true, 0 failed**; `tests/test_u20_compartments.py` = **9/9 tests pass**.

## Files added / changed (all in cwd)

- `scripts/u20/full_init_probe.py` — runs shipped `/init` in `--network none` container; observes state modes, uid1002 socket, uid1000 client, llama process.
- `scripts/u20/socket_client.py` — uid 1000 Unix-socket client for `/run/holoio/tool.sock`.
- `scripts/u20/bwrap_tool_probe.py` — exercises shipped `userland_agent.py` `sandbox_probe`/`bwrap_prefix`/`run_tool_blocks` under bwrap.
- `scripts/u20/priv_wrapper.py` — runs shipped agent as uid 1000 in privileged container (no `/init`, avoids poweroff) and the forced bwrap probe, records process tree.
- `scripts/u20/verify_u20.py` — aggregates release JSON + probe evidence into 51 assertions.
- `scripts/u20/run_all.sh` — reproducible download/import/probe/assert pipeline.
- `tests/test_u20_compartments.py` — 9 unittest assertions over the evidence and shipped source.
- `docs/U20_COMPARTMENTS.md` — detailed method, evidence, limitations.
- `results/u20/u20_verification.json` — machine-readable 51-check result.
- `results/u20/container_default_full_init.json` + `.log` — default container probe evidence.
- `results/u20/container_priv_bwrap.json` + `.agent.log` — bwrap-enabled probe evidence.
- `results/u20/unittest_u20.log`, `results/u20/container_*_runner.out` — command/test logs.
- `userland_fetched/` — fetched public v0.2.0 release JSONs, logs, source, `SHA256SUMS`, `rootfs.tar.gz` for independent verification.
- `RESULT.md` — this file.

No existing repo source files were modified.

## Commands run (representative)

```bash
curl -sS https://api.github.com/repos/staccDOTsol/holoio-userland/git/trees/main?recursive=1 -o userland_fetched/tree.json
curl -sSL .../releases/download/v0.2.0/rootfs.tar.gz -o userland_fetched/rootfs.tar.gz
sha256sum userland_fetched/rootfs.tar.gz   # 48da637d... matches SHA256SUMS
podman import -q userland_fetched/rootfs.tar.gz localhost/u20-verify:v0.2.0
podman run --rm --network none -v "$PWD/scripts/u20:/probe:ro" -v "$PWD/results/u20:/out" \
  --entrypoint /usr/bin/python3 localhost/u20-verify:v0.2.0 \
  /probe/full_init_probe.py /out/container_default_full_init.json
podman run --rm --privileged --network none -v "$PWD/scripts/u20:/probe:ro" -v "$PWD/results/u20:/out" \
  --entrypoint /usr/bin/python3 localhost/u20-verify:v0.2.0 \
  /probe/priv_wrapper.py /out/container_priv_bwrap.json
/root/holoio/.venv/bin/python scripts/u20/verify_u20.py
/root/holoio/.venv/bin/python -m unittest tests.test_u20_compartments -v
```

Probe timings: default container `/init` ~8s; privileged agent+bwrap probe ~8s.

## Test counts

- `verify_u20.py`: **51 checks, 51 passed, 0 failed** (`results/u20/u20_verification.json`)
- `python -m unittest tests.test_u20_compartments -v`: **9 tests, 9 passed** (`results/u20/unittest_u20.log`)

## Exact evidence paths

- `results/u20/u20_verification.json`
- `results/u20/container_default_full_init.json`
- `results/u20/container_priv_bwrap.json`
- `results/u20/container_default_full_init.log`
- `results/u20/container_priv_bwrap.agent.log`
- `results/u20/container_default_runner.out`
- `results/u20/container_priv_runner.out`
- `results/u20/unittest_u20.log`
- `userland_fetched/release_v020_e2e_container.json`
- `userland_fetched/release_v020_e2e_boot_direct.json`
- `userland_fetched/release_v020_e2e_boot_iso.json`
- `userland_fetched/release_v020_e2e_installed_boot.json`
- `userland_fetched/asset_v020_amd64-e2e_container.json`
- `userland_fetched/asset_v020_arm64-e2e_container.json`
- `userland_fetched/agent/userland_agent.py`, `userland_fetched/agent/tool_runner.py`, `userland_fetched/rootfs/init`

## Remaining gaps / honest limitations

1. All six upstream release v0.2.0 E2E JSONs still record `sandbox="uid-compartment"` and contain no explicit fields for key mode 700, tool.sock uid1002, bwrap, or model subprocess. Upstream `scripts/e2e_summary.py` would need new assertions/markers to close that reporting gap in future releases. Bwrap was exercised here on the shipped rootfs in a namespaces-permitting privileged container, not in the original GitHub Actions container or published KVM boot serial logs.
2. **Real bug found in shipped bwrap tool path:** under bwrap, tool commands run as uid 1000 while `/home/ai/workspace` is `1002:1002` mode `0755` (owned by tool uid for the fallback path), so `touch /home/ai/workspace/...` returns `Permission denied` (`WRC=1`). Invented-tool writes under bwrap would fail. Recorded in `u20_verification.json` under `observations.bwrap_workspace_write_limitation`; no upstream fix deployed. Candidate fix: group-share workspace (`1002:1000`, 0770) or align bwrap tool uid/ownership in `rootfs/init`/`userland_agent.py`.
3. This is local verification against the published release artifact on Cherry (`podman`, host kernel 6.8.0-149-generic); not a live deployment and not an upstream release upload (`live_deployed=false`).
