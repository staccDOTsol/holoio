# AMD next step (HoloIO 9B reflash)

1. Keep the AMD on or power it off. Do not wipe anything.
2. Plug an 8GB+ USB stick into the Mac.
3. Reply `usb ready`.
4. I will write the new HoloIO image to the USB: Qwen3.5-9B abliterated Q4_K_M (not the tiny 0.8B), anti-repeat self-loop, graph compute buy/sell, verbose console logs, Vulkan RADV GPU initramfs.
5. Then boot AMD from the USB (boot menu -> USB) and let the installer run.

Why the old one was 0.8B: v0.2.0 userland was pinned to Qwen3.5-0.8B abliterated v3 (535MB) for the 2GB-RAM CPU baseline VM/ISO size. That was the wrong choice for a 32GB Strix Halo laptop and caused the repeating loop.
