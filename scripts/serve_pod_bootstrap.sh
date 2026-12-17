#!/bin/bash
# RunPod persistent serving pod bootstrap: download released artifacts, start combined worker.
# HoloIO-4 checkpoint may not be uploaded to the release yet; a background loop downloads it
# and serve_holoio_ladder.py late-loads it once present, without restarting the server.
set -euo pipefail
export USE_HUB_KERNELS=0
RELEASE="${HOLOIO_RELEASE_URL:-https://github.com/staccDOTsol/holoio/releases/download/holoio-ladder-20261217}"
mkdir -p /workspace/models /workspace/specialists
# Some RunPod nodes have broken IPv6; prefer IPv4 for pip/GitHub downloads.
grep -q "^precedence ::ffff:0:0/96" /etc/gai.conf 2>/dev/null || echo "precedence ::ffff:0:0/96  100" >> /etc/gai.conf
python3 -c "import numpy, safetensors, cryptography" 2>/dev/null || python3 -m pip install -q numpy safetensors cryptography
python3 -m pip install -q -U transformers accelerate
if [ ! -s /workspace/models/holoio3_v4.safetensors ]; then
  while true; do
    if curl -4 -fL -sS --retry 2 --max-time 900 -o /workspace/models/holoio3_v4.safetensors.part "$RELEASE/holoio3_v4.safetensors"; then
      mv /workspace/models/holoio3_v4.safetensors.part /workspace/models/holoio3_v4.safetensors
      echo "[bootstrap] holoio3 checkpoint downloaded" >&2
      break
    fi
    sleep 15
  done
fi
if [ ! -s /workspace/models/holoio4.safetensors ]; then
  (
    while true; do
      if curl -4 -fL -sS --retry 2 --max-time 900 -o /workspace/models/holoio4.safetensors.part "$RELEASE/holoio4.safetensors"; then
        mv /workspace/models/holoio4.safetensors.part /workspace/models/holoio4.safetensors
        echo "[bootstrap] holoio4 checkpoint downloaded" >&2
        break
      fi
      sleep 20
    done
  ) &
fi
if [ ! -f /workspace/specialists/qwen3.5-0.8b/reasoning-decision/adapter.safetensors ]; then
  curl -4 -fL -sS --retry 5 -o /workspace/specialists.zip "$RELEASE/specialist_qwen3.5-0.8b_adapters.zip"
  python3 -c "import zipfile; zipfile.ZipFile('/workspace/specialists.zip').extractall('/workspace')"
fi
exec python3 -u scripts/serve_holoio_ladder.py \
  --host 0.0.0.0 --port 19123 \
  --model holoio-3=/workspace/models/holoio3_v4.safetensors \
  --model holoio-4=/workspace/models/holoio4.safetensors \
  --specialist-base Qwen/Qwen3.5-0.8B \
  --specialist-adapters /workspace/specialists/qwen3.5-0.8b
