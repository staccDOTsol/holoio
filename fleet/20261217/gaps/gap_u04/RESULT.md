# gap_u04 RESULT — SPEC_HOLOIO §21 / U04

Item: **U04 — Online-capable, never network-dependent**
Proposed status: **pass** (local code fixed and verified with a live network; old GitHub v0.2.0 release artifacts remain unpatched/unrepublished).

## Why this closes U04

The stated gap was: offline operability was proven, but the opportunistic online bring-up
(DHCP/driver/network success path) was never exercised with a live network; `online_checked=true`
only meant the probe ran and returned offline.

I reproduced the gap on the published `v0.2.0` initramfs under QEMU/KVM with a live user-mode
network: `eth0` came up with the baked `virtio_net` driver, but `rootfs/init` ran
`timeout 5 dhcpcd -1 -t 3 -w`, which killed `dhcpcd` during DHCP/ARP probing. The banner still
reported `offline=true` and the probe `online:false` despite a working QEMU DHCP server
(`evidence/baseline_release_v0.2.0/`).

I fixed the userland code and proved both branches with real execution:

- `rootfs/init`: waits only if no default IPv4 route exists (does not disturb container networking),
  gives baked `dhcpcd` enough time for DHCP + ARP probing (`timeout 15 dhcpcd -4 -1 -t 6 -w`), adds a
  baked busybox `udhcpc` fallback, emits structured `HOLOIO_USERLAND_NET`, and supports optional
  `holoio.netprobe=<url>` for a real outbound probe. No runtime package fetch, no DNS dependency, no
  sshd, no operator.
- `agent/userland_agent.py`: network state is now dynamic (`offline` is `not online`) in `boot.json`,
  boot cairn, banner, turn records and `hr1` receipt payload; the ready line reports
  `network=online|offline`. Online receipts still carry `slot: 0` (no chain anchor in userland).
- `scripts/e2e_summary.py`: supports `--network online --require-probe` and validates
  banner/turn/receipt `offline:false`, structured default route, and `netcheck --probe` success;
  offline checks are preserved unchanged.
- `scripts/e2e_online_test.sh`: reproducible QEMU/KVM network E2E (virtio-net, e1000, or `-nic none`).
- `tests/test_online_capability.py`: 4 static/functional checks (baked DHCP tools/modules, no
  runtime fetch/sshd/login, dynamic offline state, online E2E summary checks).
- `SPEC.md` / `README.md`: documented online bring-up/E2E and removed the contradictory
  "adding networking is out of scope" non-claim.

## Evidence (all under `/root/holoio-swarm/workers/gap_u04/evidence/`)

Summary JSON: `evidence/u04_evidence_summary.json`

| Run | Checks | Result | Network evidence |
|---|---:|---|---|
| QEMU/KVM online, virtio-net, patched initramfs | 17/17 | all true | DHCP 10.0.2.15, route via 10.0.2.2, DNS 10.0.2.3, probe `https://aichat.fyi/` = 200 |
| QEMU/KVM online, e1000, patched initramfs | 17/17 | all true | baked e1000 driver + same DHCP/route/probe 200 |
| QEMU/KVM online, `dhcpcd` removed, udhcpc fallback | 17/17 | all true | busybox udhcpc DHCP/route + probe 200 |
| QEMU/KVM offline, `-nic none`, patched initramfs | 15/15 | all true | `offline=true`, no routes |
| Podman container `--network none`, patched rootfs | 15/15 | all true | `offline=true`, no routes |
| Podman container `--network bridge`, patched rootfs | 16/16 | all true | preconfigured route preserved, `offline=false`; separate `netcheck --probe` = 200 |
| **Total** | **97/97** | **6/6 runs all true** | |

Per-run artifacts:
- `evidence/online_virtio/e2e_online_virtio.json`, `.../e2e_virtio_serial.log`
- `evidence/online_e1000/e2e_online_e1000.json`, `.../e2e_e1000_serial.log`
- `evidence/online_udhcpc_fallback/e2e_online_virtio.json`, `.../e2e_virtio_serial.log`
- `evidence/offline_nic_none/e2e_offline_none.json`, `.../e2e_none_serial.log`
- `evidence/offline_container_patched/e2e_container.json`, `.../serial.log`
- `evidence/online_container_patched/e2e_container.json`, `.../serial.log`, `netcheck_probe.json`
- `evidence/baseline_release_v0.2.0/` — reproduced old release failure: expected-online checks all
  false, `banner.offline=true`; debug serial shows dhcpcd ACK/ARP-probe then `timed out` under the
  old 5s timeout. `receipt_verify.json` is valid for that offline receipt.
- `evidence/holoio_userland_u04.patch` — full diff of the userland changes (437 lines).
- `evidence/ARTIFACT_SHA256SUMS` — hashes of kernel, release initramfs, patched initramfs,
  patched rootfs, fallback initramfs.

## Commands run (high level)

```bash
# checksums of release kernel/initramfs
sha256sum -c SHA256SUMS.part

# baseline release initramfs online QEMU (reproduced offline=true / DHCP timeout)
qemu-system-x86_64 -enable-kvm -cpu host -M pc -m 2048 -smp 4 \
  -display none -serial file:... -monitor none -no-reboot \
  -netdev user,id=net0 -device virtio-net-pci,netdev=net0 \
  -kernel vmlinuz-virt -initrd initramfs-holoio-userland.cpio.gz \
  -append "console=ttyS0 holoio.oneshot=1"

# static/functional tests
/root/holoio/.venv/bin/python tests/test_online_capability.py   # 4/4 PASS
python3 -m py_compile agent/userland_agent.py scripts/e2e_summary.py

# final patched QEMU E2E runs
./scripts/e2e_online_test.sh ../vmlinuz-virt ../patched-initramfs.cpio.gz \
  ../evidence/online_virtio virtio https://aichat.fyi/
./scripts/e2e_online_test.sh ../vmlinuz-virt ../patched-initramfs.cpio.gz \
  ../evidence/online_e1000 e1000 https://aichat.fyi/
./scripts/e2e_online_test.sh ../vmlinuz-virt ../patched-initramfs.cpio.gz \
  ../evidence/offline_nic_none none
./scripts/e2e_online_test.sh ../vmlinuz-virt ../fallback-udhcpc-initramfs.cpio.gz \
  ../evidence/online_udhcpc_fallback virtio https://aichat.fyi/

# patched container offline + online
podman import patched-rootfs.tar.gz holoio-userland:patched
podman run --rm --network none -e HOLOIO_ONESHOT=1 --entrypoint /init holoio-userland:patched
podman run --rm --network bridge -e HOLOIO_ONESHOT=1 --entrypoint /init holoio-userland:patched

# receipt verification for every log (all rc=0)
python3 scripts/verify_receipt.py --log <each serial/log>
```

Live public endpoint used: `https://aichat.fyi/` (guest probe returned `{"ok": true, "status": 200}`
for these runs; host curl also returned 200).

## Honest limits / remaining gaps

- **Not published:** the code changes are in this worker's `holoio-userland/` clone only. I did not
  push to GitHub or rebuild/republish v0.2.0 release assets. The published v0.2.0 ISO/initramfs
  still has the 5-second `dhcpcd` timeout and will still report offline under a working DHCP
  network. Republishing a new release (or pushing this patch to `main` and letting CI build) is the
  remaining deployment step.
- **Live vs local:** “live network” here is real QEMU/KVM user-mode networking (real DHCP server +
  DNS + outbound HTTPS to a public endpoint) and Podman bridge networking on this Cherry host.
  No physical Ethernet NIC/hardware DHCP LAN was tested (drivers `r8169`, `e1000e`, USB NICs were
  only static-checked/baked; QEMU exercised `virtio_net` and `e1000`). No live deployment was
  performed; `live_deployed=false`.
- Online receipts still use `slot: 0` because userland does not anchor to Solana; only the
  `offline` flag is dynamic. This is outside U04's scope but stated for honesty.
- Model prose sometimes says "offline" even when the machine probe says `online:true`; that is
  model-quality noise from the 0.8B model, not network state. Machine-checked banner/turn/receipt/
  NET/netprobe fields and the guest HTTP 200 are the evidence.
