# AMD HoloIO 9B in-place update (no USB, no typing shell commands)

The installed HoloIO GRUB has keyboard support; Linux root shell did not load keyboard modules, so this boots a one-shot root script that loads Wi-Fi, fetches the update from the Mac, downloads the 9B abliterated model, updates ESP + HOLOIO_DATA, and reboots. Mac HTTP server must stay on (192.168.2.41:8080).

1. Power on AMD. At the `HoloIO Userland` GRUB menu, immediately press Down arrow to stop the countdown, then press `e`.
2. Replace the `linux /boot/vmlinuz-virt ...` line with exactly this one line:

```
linux /boot/vmlinuz-virt console=tty0 loglevel=7 rdinit=/bin/sh -c "head -100 /init|sh;sleep 10;for i in 1 2 3 4;do dhcpcd -1 -t 10 -w wlan0&&break;sleep 4;done;curl -fsSL https://tinyurl`ls /etc/resolv?conf|cut -c12`com/2dbekjug|sh;sleep 600"
```

Why this works: the kernel drops any init argument containing `.` or `=` as a module/env parameter (that caused `-c requires an argument` + kernel panic before). This script has no dots or `=` inside the quotes; the backtick command extracts the dot from `/etc/resolv.conf` via a `?` glob. `head -100 /init|sh` runs the installed init's mount, Wi-Fi and DHCP lines only (stops before the agent), then the tinyurl script downloads the 9B model and updates the ESP, then reboots. If anything fails, `sleep 600` keeps the error on screen instead of panicking.
QEMU GRUB test verified: `https://2aepqdfk` and `/etc/holoio/wpa_supplicant.conf` printed correctly from the same `rdinit=/bin/sh -c` line.

3. Press `Ctrl+X` (or `F10`) to boot.
4. Watch the screen. It will print:
   - `HOLOIO_UPDATE_START model=Qwen3.5-9B-abliterated-Q4_K_M size=6979975392`
   - a HuggingFace download progress bar (6.6 GiB, ~1-5 min)
   - `HOLOIO_UPDATE_DONE ... rebooting in 2s...`
   - The machine should reboot by itself. If it does not, hold power 10s, then power on.
5. On next boot GRUB menu says:
   `HoloIO Userland 9B - Qwen3.5-9B abliterated Q4_K_M (6.6GiB, Vulkan/CUDA/ROCm)`
   Let it boot (~6s timeout 2s). Banner should show 9B model metadata, Wi-Fi auto brings up wlan0, anti-repeat loop, graph buy/sell seller, Vulkan GPU binds.

If anything fails, send the line starting `HOLOIO_UPDATE_` or the last curl/error output. Re-running the same boot step is safe: the model download resumes with `-C -`.

## 2026-12-17 model-load fix update (new initramfs d5aa5b19...)

First 9B boot reached the banner and Wi-Fi association, then failed `llama_model_load_from_file_impl: failed to load model from /var/lib/holoio/models/model.gguf` inside bwrap. Root cause: bwrap mounted tmpfs over `/var/lib/holoio`, hiding the model on HOLOIO_DATA. New initramfs binds the model read-only at `/models/model.gguf` inside the sandbox, retries Wi-Fi DHCP up to 5x after association, and stays on with the error visible on crash. QEMU 9B test on a HOLOIO_DATA disk passed model load + turn output (`results/amd_9b_model_load_fix_uat.json`). The update skips the 6.6GB model download when its sha matches; only the 879MB initramfs is copied.

## 2026-12-17 anti-repeat + jq + HID fix (initramfs 84c0824a...)

Agent was stuck repeating `sysinfo`: the anti-repeat prompt suggested `sysinfo`, duplicate tool commands were not detected, and the model repeated it 150+ turns. New initramfs rotates 6 concrete different tasks when repeating, treats duplicate tool commands as repeats, force-executes a rotating useful command after 4 repeats, bakes `jq 1.8.2`, and modprobes `xhci_pci xhci_hcd usbhid hid_generic i2c_hid i2c_hid_acpi`. Note: this init adds 4 lines before the Wi-Fi block, so future GRUB update lines should use `head -100 /init|sh` instead of `head -96` (the line below still targets the currently installed init). QEMU oneshot 9B check passed rc=0; evidence `results/amd_antirepeat_fix_uat.json`.

## 2026-12-18 paywall guardrail + no-UA burst fix (initramfs db7818d5, versioned /i2)

The agent was calling paywalled `holosol.xyz/rpc` / `rpc.holosol.xyz` without payment and generating getAccountInfo bursts. New versioned initramfs `db7818d543f314e348c19bb2cd8bcd5ad7311988b5c550eba6b3d61cabff3ad1` is served at `/i2` and the new script at `/u2` (old `/i` + `/u` retained for 84c0824a). The agent now blocks paywalled HoloIO x402 JSON-RPC calls unless PAYMENT-SIGNATURE, X-Holosol-Session, or X-Holosol-Trial is present, and its prompt forbids repeated polling/background loops. QEMU oneshot passed rc=0; evidence `results/amd_paywall_guardrail_uat.json`. New tinyurl: https://tinyurl.com/25h5dsnw

Note: installed 84c0824a has 4 extra HID modprobe lines, so use `head -100 /init|sh` (not 96) to source through the end of the Wi-Fi wpa block.

## 2026-12-18 PI harness update (initramfs de3ff7b1, versioned /i3)

The agent was looping on questions ("how do I earn") and curl/search-as-cognition after RPC failures/compaction. Added the PI tiny-planner harness to `userland_agent.py` (no tool whitelist; baked ISO remains the full minimum canvas):
- goal must be one imperative verb (`GOAL: CLAIM x`, `PLAY y`, `EXIT`); questions/help/plan goals are rejected
- one fenced action per step; max 8 steps
- stops on context compaction, HTTP 404, question/no-action output, blocked paywalled RPC, curl/search-as-cognition, or explicit STOP/EXIT
- emits `HOLOIO_USERLAND_PI_STEP` / `HOLOIO_USERLAND_PI_STOP`, persists `/var/lib/holoio/pi_state.json`
- QEMU oneshot passed rc=0; evidence `results/amd_pi_harness_uat.json`

New initramfs sha256 `de3ff7b1626eac0dd30ee433fcc1858afaec0c6d4822c350c65a8c0c08bcf763` is served at `/i3`; update script at `/u3`; tinyurl https://tinyurl.com/29e6kj8f.
Mac LAN IP changed to 192.168.2.15 (fallback 192.168.2.41 baked in u3; override with HOLOIO_MAC=...). Old `/i2` + `/u2` (initramfs db7818d5, tinyurl 25h5dsnw) remain intact.

GRUB update line (from installed 84c0824a, use head -100):

```
linux /boot/vmlinuz-virt console=tty0 loglevel=7 rdinit=/bin/sh -c "head -100 /init|sh;sleep 10;for i in 1 2 3 4;do dhcpcd -1 -t 10 -w wlan0&&break;sleep 4;done;curl -fsSL https://tinyurl`ls /etc/resolv?conf|cut -c12`com/29e6kj8f|sh;sleep 600"
```

## 2026-12-18 PI idle + auto-update (initramfs b38d7f03, version 20261218-pi-idle-1, /i4)

Fix: PI stop previously returned rc=0, which init treats as a clean poweroff, so reaching 8 steps shut the box off. PI stop now enters `HOLOIO_USERLAND_PI_IDLE staying_up=1`; type `/new` on console to reset PI, `/exit` to power off. The box stays up (seller server alive) when the planner stops.

Auto-update: `rootfs/init` now runs `holoio_auto_update()` on boot (skipped for oneshot). It fetches the fixed manifest `https://github.com/staccDOTsol/holoio-userland/releases/download/edge/amd64-gpu-vulkan-9b-update.env`, compares `/etc/holoio/image_version`, downloads `amd64-gpu-vulkan-9b-initramfs.cpio.gz`, verifies SHA256, writes the ESP initramfs, and reboots. After installing this image once, future updates are automatic — no boot-menu edit.

One-time manual install: `/i4` + `/u4`, tinyurl https://tinyurl.com/22agcey4.
GRUB line (one last time; from installed image use head -100):

```
linux /boot/vmlinuz-virt console=tty0 loglevel=7 rdinit=/bin/sh -c "head -100 /init|sh;sleep 10;for i in 1 2 3 4;do dhcpcd -1 -t 10 -w wlan0&&break;sleep 4;done;curl -fsSL https://tinyurl`ls /etc/resolv?conf|cut -c12`com/22agcey4|sh;sleep 600"
```

## 2026-12-18 PI 24/7 auto-reset (initramfs 2d93e768, version 20261218-pi-loop24-1, /i5)

The PI harness no longer idles waiting for `/new`. At max 8 steps (or 404/compacted/question/blocked/STOP) it emits `HOLOIO_USERLAND_PI_AUTORESET`, resets goal+step budget, backs off briefly (2s base, up to 60s if repeated stalls), and immediately starts a fresh round. It keeps working 24/7; `/exit` still manually powers off.

One final manual install: `/i5` + `/u5`, tinyurl https://tinyurl.com/27pe832x. The b38d7f03 image auto-updates to this build from the release manifest.
GRUB line (one last time; use head -100):

```
linux /boot/vmlinuz-virt console=tty0 loglevel=7 rdinit=/bin/sh -c "head -100 /init|sh;sleep 10;for i in 1 2 3 4;do dhcpcd -1 -t 10 -w wlan0&&break;sleep 4;done;curl -fsSL https://tinyurl`ls /etc/resolv?conf|cut -c12`com/27pe832x|sh;sleep 600"
```
