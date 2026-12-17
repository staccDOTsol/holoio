# AMD HoloIO 9B in-place update (no USB, no typing shell commands)

The installed HoloIO GRUB has keyboard support; Linux root shell did not load keyboard modules, so this boots a one-shot root script that loads Wi-Fi, fetches the update from the Mac, downloads the 9B abliterated model, updates ESP + HOLOIO_DATA, and reboots. Mac HTTP server must stay on (192.168.2.41:8080).

1. Power on AMD. At the `HoloIO Userland` GRUB menu, immediately press Down arrow to stop the countdown, then press `e`.
2. Replace the `linux /boot/vmlinuz-virt ...` line with exactly this one line:

```
linux /boot/vmlinuz-virt console=tty0 loglevel=7 rdinit=/bin/sh -c "mount -t proc proc /proc;mount -t sysfs sysfs /sys;mount -t devtmpfs devtmpfs /dev;modprobe mt7925e;ip link set wlan0 up;wpa_supplicant -B -i wlan0 -c /etc/holoio/wpa_supplicant.conf -D nl80211;sleep 8;dhcpcd -1 -w wlan0;curl -fsSL http://192.168.2.41:8080/u|sh"
```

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
