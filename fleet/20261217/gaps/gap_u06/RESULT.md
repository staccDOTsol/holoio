# U06 — Capability compartments (Qubes pattern): Bubblewrap compartments

- Item id: `U06` (SPEC_HOLOIO section 21, priority high)
- Proposed status: **partial** (technical fix + real local KVM E2E pass, but not published/rebuilt into the public GitHub release; container E2E still uses the uid-compartment fallback)
- live_deployed: **false** — all results are local/self-run. No GitHub release assets or `holoio-userland` main branch were modified/uploaded.

## Justification

Root cause of the release E2E fallback was found and fixed. The initramfs root is the
kernel `rootfs` (ramfs), which has no parent mount, so Bubblewrap `pivot_root()` fails
`EINVAL`; and a plain `chroot` makes `create_user_ns()` fail `EPERM`
(`current_chrooted()`). `rootfs/init` now re-roots the initramfs tree onto a 16 MiB
tmpfs mount via `cd /newroot; mount --move /newroot /; exec /usr/sbin/chroot . /init`
(with fallback if mounts are not permitted). `userland_agent.py` now runs real
Bubblewrap boundary self-checks at boot (`HOLOIO_USERLAND_COMPARTMENT`), handles
per-command timeouts with process-group kill + exit 124, and workspace permissions
(owner 1000, group 1002, mode 2775) let both uid-1000 bwrap and uid-1002 relay write.

Real QEMU/KVM direct boot of the rebuilt image now shows `sandbox=bwrap` with
`compartment_selfcheck=true`, summary `all_checks_true=true` (17/17), and
`tests/test_u06_compartments.py` 44/44 boundary assertions pass (key hidden, ro root,
private tmp, cleared env, isolated user/mnt/pid/ipc/uts/net namespaces, separate
network capability via `--share-net`, 1s timeout on `sleep 5` measured 1001 ms).
Full details: `docs/U06_COMPARTMENTS.md`.

Remaining gap to `pass`: the public release v0.2.0 assets/CI were not rebuilt and
uploaded, so published release E2E JSON/logs still report `sandbox=uid-compartment`;
container `--network none` E2E in this worker passes 16/16 but still uses the
uid-compartment relay fallback (default podman lacks CAP_SYS_ADMIN for the tmpfs
re-root bootstrap). ISO GRUB and installed-disk UEFI boots were not rebuilt/re-run.

## Files changed/added (all under `/root/holoio-swarm/workers/gap_u06`)

Userland patch tree `holoio-userland/` (diff against public main `bed389a3` in
`results/u06_userland.patch`, 477 lines):
- `holoio-userland/rootfs/init`: tmpfs-root bootstrap (`HOLOIO_ROOT_SWITCHED=1`),
  workspace ownership 1000:1002 mode 2775, fallback cleanup.
- `holoio-userland/agent/userland_agent.py`: `compartment_selfcheck()`,
  `compartment_fallback_check()`, `HOLOIO_USERLAND_COMPARTMENT` event, banner
  `compartment_selfcheck`, timeout handling in `run_tool_blocks()`.
- `holoio-userland/scripts/e2e_summary.py`: parses compartment event and requires
  bwrap+selfcheck in boot mode; container accepts bwrap or uid-1002 relay fallback.
- `holoio-userland/rootfs/init`, `scripts/build_remote.sh`, `Dockerfile`: workspace
  ownership/mode for shared signer/tool write.
- `holoio-userland/README.md`, `SPEC.md`: docs updated for bootstrap, workspace mode,
  and compartment self-check.

Worker scripts/tests/docs:
- `scripts/u06_rebuild_rootfs.sh` — apply patched files to extracted release rootfs,
  repack `rootfs.tar.gz` + `initramfs-holoio-userland.cpio.gz`.
- `tests/test_u06_compartments.py` — asserts all real boundary check values from the
  boot evidence (44 assertions).
- `docs/U06_COMPARTMENTS.md` — root cause, fix, evidence table, limitations.
- `results/build/rootfs.tar.gz` and `results/build/initramfs-holoio-userland.cpio.gz`
  (locally rebuilt artifacts, 1.2 GB; hashes in `results/build/SHA256SUMS`).
- `results/u06_userland.patch`, `results/u06_sha256sums.txt`.

## Commands run

```
python3 -m py_compile holoio-userland/agent/userland_agent.py \
  holoio-userland/agent/tool_runner.py holoio-userland/scripts/e2e_summary.py
./scripts/u06_rebuild_rootfs.sh /tmp/u06/rootfs ./holoio-userland results/build
timeout 210 qemu-system-x86_64 -enable-kvm -cpu host -M pc -m 2048 -smp 4 \
  -display none -serial file:results/e2e_boot_direct_serial.log -monitor none -no-reboot \
  -kernel results/build/vmlinuz-virt \
  -initrd results/build/initramfs-holoio-userland.cpio.gz \
  -append "console=ttyS0 holoio.oneshot=1"
python3 holoio-userland/scripts/e2e_summary.py --mode boot \
  --log results/e2e_boot_direct_serial.log --out results/u06_e2e_boot_direct.json
python3 tests/test_u06_compartments.py
# container fallback check (podman --network none, rebuilt rootfs.tar.gz)
podman import results/build/rootfs.tar.gz holoio-u06:test ...
podman create --name u06-container --network none -e HOLOIO_ONESHOT=1 \
  --entrypoint /init holoio-u06:test
podman start -a u06-container > results/e2e_container_u06_stdout.log 2>&1
python3 holoio-userland/scripts/e2e_summary.py --mode container \
  --log results/e2e_container_u06_stdout.log --out results/u06_e2e_container.json
```

## Test counts / results

- QEMU/KVM direct boot E2E: **17/17 checks true** (`results/u06_e2e_boot_direct.json`,
  `all_checks_true=true`, `banner.sandbox="bwrap"`, `compartment.all_true=true`).
- Compartment boundary assertions: **44/44 pass, 0 failures**
  (`tests/test_u06_compartments.py`).
- Container `--network none` E2E: **16/16 checks true**, but `sandbox=uid-compartment`
  fallback with relay `uid=1002` (`results/u06_e2e_container.json`). Not bwrap.
- QEMU process exit `qemu_rc=0`; model turn output non-empty; boot cairn + turn hr1
  receipts verified by `e2e_summary.py`.

Actual observed boundary values from boot event:
- model key visible=false, `/var/lib/holoio` entries=[]; tool key visible=false,
  entries=[]; `/var/lib/holoio` hidden with tmpfs in both compartments.
- `etc_write` (ro root) false for both; `tmp_write` true and parent has no file for both.
- workspace write false (model, ro root) / true (tool, rw bind).
- env keys only `HOME,PATH,PWD` (no `HOLOIO_*`/`SECRET_*` leak).
- namespace inodes differ from parent for user/mnt/pid/ipc/uts/net; model/tool net_dev
  offline = `["lo"]`; `share_net=True` probe net inode == parent and net_dev
  `["eth0","lo"]` == parent.
- timeout probe: `timed_out=true`, `exit=124`, elapsed 1001 ms, `late_output=false`.

## Evidence paths

- `results/u06_e2e_boot_direct.json` — boot E2E summary (bwrap, all true).
- `results/e2e_boot_direct_serial.log` — full real QEMU serial log with
  `HOLOIO_USERLAND_BANNER`, `HOLOIO_USERLAND_COMPARTMENT`, `HOLOIO_USERLAND_TURN`.
- `tests/test_u06_compartments.py` — 44 boundary assertions over the above.
- `results/u06_e2e_container.json` + `results/e2e_container_u06_stdout.log` —
  container fallback E2E.
- `results/build/` artifacts + `results/u06_sha256sums.txt`.
- `docs/U06_COMPARTMENTS.md`, `results/u06_userland.patch`.

## Remaining gap / honest limitations

1. Public release and upstream repo not updated (no GitHub push/release upload);
   published v0.2.0 E2E JSON still shows `sandbox=uid-compartment`. Need push patch
   + CI rebuild/upload of ISO/initramfs/rootfs/E2E JSON for release E2E to show bwrap.
2. Container E2E under default podman still falls back to uid-compartment (no
   CAP_SYS_ADMIN for tmpfs re-root mount); needs a container runtime with mount/namespace
   capability or a different container-safe bootstrap to exercise bwrap there.
3. ISO GRUB boot and installed-disk UEFI boot were not rerun after the init change;
   only direct kernel/initrd KVM boot was rebuilt and verified.
4. In-guest model output did not include a fenced `sh` tool block, so the model-generated
   tool path was exercised by the boot compartment self-check (same bwrap prefix,
   real workspace/key/tmp/ro-root negative probes) rather than a model tool call;
   per-command timeout was exercised by a real `sleep 5` inside bwrap.
5. Online grant tested structurally (`--share-net` same netns/eth0 as parent), not
   with a live DHCP/internet call (offline QEMU boot).
6. Self-run local evidence, no outside verifier/hardware attestation.
