# AMD wipe/install over PXE (no USB)

Network: Mac en0 `192.168.2.41/24` -> router `192.168.2.1`; AMD `192.168.2.10/24` (Windows, admin SSH `stacc@100.116.59.23` / alias `amd`).
UEFI firmware already has a network boot entry: `UEFI:Network Device` GUID `{f216e928-f3ac-11f1-938b-806e6f6e6963}`.

## Files prepared (verified)
- `pxe/vmlinuz-virt` 10,867,712 B (HoloIO Userland v0.2.0 release).
- `pxe/initramfs-holoio-userland.cpio.gz` 590,023,775 B.
- `pxe/tftp/ipxe.efi` 1.1 MB PE32+ UEFI iPXE binary (boot.ipxe.org/x86_64-efi/ipxe.efi); `snponly.efi` 304 KB backup.
- `pxe/boot.ipxe`: kernel `http://192.168.2.41:8080/vmlinuz-virt console=tty0 console=ttyS0 quiet holoio.install=1`; initrd `http://192.168.2.41:8080/initramfs-holoio-userland.cpio.gz`; boot. `holoio.install=1` WIPES the first disk.
- `pxe/dnsmasq.conf` syntax-checked: proxyDHCP (`dhcp-range=192.168.2.0,proxy`) + TFTP `ipxe.efi` + iPXE HTTP chainload `/boot.ipxe`.
- HTTP server running on Mac port 8080 (`http_boot_ipxe=200`, `http_kernel=200`).
- `pxe/start_pxe.sh`: starts HTTP if needed + runs dnsmasq (REQUIRES root; Mac user has no passwordless sudo).
- `pxe/pxe_next_boot_amd.sh`: sets `{fwbootmgr} bootsequence {f216e928-f3ac-11f1-938b-806e6f6e6963}` and reboots AMD in 5s.

## Steps when ready
1. Mac terminal: `sudo /Users/stacc/holoio/pxe/start_pxe.sh` (one root step; leave running).
2. Confirm backup: AMD iCloud 16G manifest + private GitHub `staccDOTsol/amd-projects-backup-20261217` pushed commit 1702008 (21:53:15Z).
3. Trigger network boot: `~/holoio/pxe/pxe_next_boot_amd.sh` (or manually reboot AMD and choose network boot / F12).
4. Watch AMD console: iPXE loads kernel+initramfs; init runs installer with `holoio.install=1`, wipes first disk, creates GPT 1.5GiB ESP + HOLOIO_DATA ext4, installs GRUB + HoloIO Userland; 10s human-enter window is optional and never gates.
5. After install completes, stop PXE server (Ctrl-C dnsmasq) so a network-boot retry cannot re-wipe. Boot installed disk/UEFI entry.
