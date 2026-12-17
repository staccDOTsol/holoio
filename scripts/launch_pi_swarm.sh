#!/bin/bash
# Launch parallel pi (DeepSeek V4.1 Flash 1214) workers on the HoloIO Swarm SPEC.
# Usage: bash scripts/launch_pi_swarm.sh [w1_receipt w2_ingest ...]
set -u
export PATH="/Users/stacc/.nvm/versions/node/v24.11.1/bin:$PATH"
SWARM_ROOT="/Users/stacc/holoio-swarm"
SRC="/Users/stacc/holoio"
ENVFILE="/Users/stacc/.config/holoio/deepseek.env"
if [ -f "$ENVFILE" ]; then source "$ENVFILE"; fi
if [ -z "${DEEPSEEK_API_KEY:-}" ]; then echo "missing DEEPSEEK_API_KEY"; exit 1; fi
PY="/Users/stacc/holoio/.venv/bin/python"
mkdir -p "$SWARM_ROOT/logs" "$SWARM_ROOT/prompts" "$SWARM_ROOT/workers"

seed_worker() {
  local name="$1"
  local d="$SWARM_ROOT/workers/$name"
  if [ -d "$d" ]; then rm -rf "$d"; fi
  mkdir -p "$d/results/e2e"
  cp -R "$SRC/holoio" "$SRC/scripts" "$SRC/tests" "$SRC/assets" "$d/"
  cp "$SRC/README.md" "$SRC/REPORT.md" "$SRC/SPEC_PLAN.md" "$SRC/REBUILD.md" "$SRC/REBUILD_v2.md" "$d/" 2>/dev/null || true
  cp "$SWARM_ROOT/NUDGE.md" "$SWARM_ROOT/STEER_NUDGE.md" "$d/" 2>/dev/null || true
  cp "/Users/stacc/SPEC.md" "$d/SPEC.md" 2>/dev/null || true
  cp "$SRC/results/eval_final.json" "$SRC/results/unit_tests.json" "$SRC/results/xmemory_bench.json" "$d/results/" 2>/dev/null || true
  cp "$SRC/results/e2e/cluster_main.json" "$SRC/results/e2e/tor_remote.json" "$SRC/results/e2e/live_bittorrent_swarm.json" "$SRC/results/e2e/amd_vulkan_bench.json" "$SRC/results/e2e/tor_live_onion_http.json" "$SRC/results/e2e/amd_raw_socket.json" "$d/results/e2e/" 2>/dev/null || true
  cp "$SRC/results/holoio-1-clean.safetensors" "$d/model.safetensors" 2>/dev/null || true
  cp "$SRC/results/holoio2_phase1.safetensors" "$d/holoio2_snapshot.safetensors" 2>/dev/null || true
  find "$d" -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true
}

launch() {
  local name="$1"
  local d="$SWARM_ROOT/workers/$name"
  local p="$SWARM_ROOT/prompts/$name.txt"
  local log="$SWARM_ROOT/logs/$name.log"
  local pidf="$SWARM_ROOT/logs/$name.pid"
  if [ ! -f "$p" ]; then echo "missing prompt $p"; return 1; fi
  seed_worker "$name"
  python3 - "$p" "$d" "$log" "$pidf" "$SWARM_ROOT/scripts/pi_runner.py" <<'PY'
import os, subprocess, sys
prompt, cwd, log, pidf, runner = sys.argv[1:6]
p = subprocess.Popen([sys.executable, runner, prompt, cwd, log, pidf, "1214"],
                     cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
PY
  sleep 1
  echo "launched $name pi_pid=$(cat "$pidf" 2>/dev/null)"
}

ALL="w1_receipt w2_ingest w3_router w4_first_test w5_holoio2 w6_xmem_cluster w7_gguf_gpu w8_docs_evidence"
if [ "$#" -gt 0 ]; then TARGETS="$*"; else TARGETS="$ALL"; fi
for w in $TARGETS; do launch "$w"; done
