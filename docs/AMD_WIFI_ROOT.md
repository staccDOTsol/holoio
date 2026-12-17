# AMD HoloIO: connect Wi-Fi from the GRUB root shell (no USB needed)

The installed HoloIO image auto-tries Wi-Fi but if it booted offline and loops, use the internal GRUB to get a temporary root shell (no login, no USB):

1. Power on AMD. At the GRUB menu (`HoloIO Userland`, 1s timeout), immediately press the Down arrow to stop the countdown.
2. Press `e` to edit. Arrow down to the line starting `linux /boot/vmlinuz-virt ...`.
3. Replace that line with:
   ```
   linux /boot/vmlinuz-virt console=tty0 loglevel=7 ignore_loglevel rdinit=/bin/sh
   ```
4. Press `Ctrl+X` (or `F10`) to boot. You get a root `#` shell in the initramfs.
5. Type this single line (copy carefully):
   ```
   mount -t proc proc /proc; mount -t sysfs sysfs /sys; mount -t devtmpfs devtmpfs /dev; modprobe mt7925e; ip link set wlan0 up; wpa_supplicant -B -i wlan0 -c /etc/holoio/wpa_supplicant.conf -D nl80211; sleep 6; dhcpcd -1 -w wlan0; ip a
   ```
6. You should see wlan0 with a 192.168.2.x address. Check internet:
   ```
   ping -c 2 1.1.1.1
   ```
7. Tell me the `ip a` output / whether ping works. The next script will update the installed disk directly (new 9B model, verbose boot, anti-repeat, graph buy/sell) using this Wi-Fi.
