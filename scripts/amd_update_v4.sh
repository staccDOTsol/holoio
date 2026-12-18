#!/bin/sh
MAC="${HOLOIO_MAC:-http://192.168.2.15:8080}"
if ! curl -fsS -m 5 "$MAC/m" -o /dev/null 2>/dev/null; then MAC="http://192.168.2.41:8080"; fi
MODEL_SHA=d7eb4fac9389d53fa576f64a6ff53e914a00bc7705dc354d1065887565147320
MODEL_SIZE=6979975392
INIT_SHA=b38d7f0327e91740a50e2367d57d737a27573535db490ef3b889234f6867de50
echo "HOLOIO_UPDATE_START model=Qwen3.5-9B-abliterated-Q4_K_M size=$MODEL_SIZE"
mount -t proc proc /proc 2>/dev/null || true
mount -t sysfs sysfs /sys 2>/dev/null || true
mount -t devtmpfs devtmpfs /dev 2>/dev/null || true
modprobe vfat nls_cp437 nls_iso8859_1 ext4 2>/dev/null || true
mkdir -p /mnt/esp /mnt/data /tmp/dl
ESP=$(/sbin/blkid -L HOLOIO_ESP)
DATA=$(/sbin/blkid -L HOLOIO_DATA)
if [ -z "$ESP" ] || [ -z "$DATA" ]; then echo "HOLOIO_UPDATE_FAIL labels ESP=$ESP DATA=$DATA"; exit 1; fi
echo "HOLOIO_UPDATE_MOUNT esp=$ESP data=$DATA"
mount "$ESP" /mnt/esp || { echo "HOLOIO_UPDATE_FAIL mount esp"; exit 1; }
mount "$DATA" /mnt/data || { echo "HOLOIO_UPDATE_FAIL mount data"; exit 1; }
mkdir -p /mnt/data/models /mnt/esp/boot/grub /mnt/esp/EFI/BOOT /mnt/esp/EFI/holoio
echo "[1/4] fetching model.json, grub, grub.cfg from $MAC"
curl -fsSL "$MAC/m" -o /mnt/data/models/model.json || { echo "HOLOIO_UPDATE_FAIL fetch m"; exit 1; }
curl -fsSL "$MAC/g" -o /tmp/dl/g.efi || { echo "HOLOIO_UPDATE_FAIL fetch g"; exit 1; }
curl -fsSL "$MAC/c" -o /tmp/dl/grub.cfg || { echo "HOLOIO_UPDATE_FAIL fetch c"; exit 1; }
if [ -f /mnt/data/models/model.gguf ] && [ "$(sha256sum /mnt/data/models/model.gguf | cut -d' ' -f1)" = "$MODEL_SHA" ]; then
  echo "[2/4] 9B model already present and verified"
else
  echo "[2/4] downloading 9B abliterated model 6.6GiB from HuggingFace (resume-safe, progress below)..."
  curl -L --fail --retry 5 -C - -o /mnt/data/models/model.gguf.part "https://huggingface.co/staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF/resolve/main/Qwen3.5-9B-The-Defiant-Fable-Uncnr-Heretic-NEO-MAX-MTP-Q4_K_M.gguf"
  RC=$?
  if [ "$RC" != "0" ]; then echo "HOLOIO_UPDATE_FAIL model download rc=$RC (re-run same command to resume)"; exit 1; fi
  H=$(sha256sum /mnt/data/models/model.gguf.part | cut -d' ' -f1)
  S=$(stat -c %s /mnt/data/models/model.gguf.part 2>/dev/null || echo 0)
  echo "HOLOIO_UPDATE_MODEL downloaded bytes=$S sha256=$H"
  if [ "$H" != "$MODEL_SHA" ] || [ "$S" != "$MODEL_SIZE" ]; then echo "HOLOIO_UPDATE_FAIL model sha/size mismatch"; exit 1; fi
  mv /mnt/data/models/model.gguf.part /mnt/data/models/model.gguf
fi
echo "[3/4] downloading new initramfs + verifying sha"
curl -fsSL "$MAC/i4" -o /tmp/dl/initramfs.cpio.gz || { echo "HOLOIO_UPDATE_FAIL fetch i"; exit 1; }
H=$(sha256sum /tmp/dl/initramfs.cpio.gz | cut -d' ' -f1)
if [ "$H" != "$INIT_SHA" ]; then echo "HOLOIO_UPDATE_FAIL initramfs sha=$H expected=$INIT_SHA"; exit 1; fi
cp /tmp/dl/initramfs.cpio.gz /mnt/esp/boot/initramfs.cpio.gz
cp /tmp/dl/g.efi /mnt/esp/EFI/BOOT/BOOTX64.EFI
cp /tmp/dl/g.efi /mnt/esp/EFI/holoio/grubx64.efi
cp /tmp/dl/grub.cfg /mnt/esp/boot/grub/grub.cfg
cp /tmp/dl/grub.cfg /mnt/esp/grub.cfg
sync
echo "[4/4] HOLOIO_UPDATE_DONE model=9B abliterated Q4_K_M initramfs=$INIT_SHA; rebooting in 2s..."
umount /mnt/data 2>/dev/null || true
umount /mnt/esp 2>/dev/null || true
sleep 2
reboot -f
