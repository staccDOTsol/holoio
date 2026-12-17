#!/bin/bash
# Wait for reaper final checkpoint, then run seed 8008 eval locally on mac1 (HoloIO-3 publish bar vs 394/436).
set -u
cd /Users/stacc/holoio
LOG=results/runpod_post_eval.log
echo "$(date -u +%FT%TZ) watcher_start" >> "$LOG"
for i in $(seq 1 720); do
  if [ -f results/runpod_reaper.json ] && [ -f results/holoio3_v2_final.safetensors ]; then
    echo "$(date -u +%FT%TZ) final_checkpoint_present running_eval" >> "$LOG"
    timeout 300 .venv/bin/python -u -m holoio.eval --checkpoint results/holoio3_v2_final.safetensors --corpus v2 --seed 8008 --per-task 40 --out results/eval_holoio3_v2_final_seed8008.json > results/eval_holoio3_v2_final_seed8008.log 2>&1
    rc=$?
    echo "$(date -u +%FT%TZ) eval_exit=$rc" >> "$LOG"
    python3 - <<'PY' >> "$LOG" 2>&1
import json,os
p='results/eval_holoio3_v2_final_seed8008.json'
if os.path.exists(p):
    d=json.load(open(p)); h=d.get('heldout_exact') or d
    print('RESULT', round(h['overall'],4), h['ok'], '/', h['n'], 'elapsed', d.get('elapsed_s'))
    print('BAR_MET', h['ok']>394)
else: print('NO_EVAL_JSON')
PY
    exit 0
  fi
  sleep 15
done
echo "$(date -u +%FT%TZ) watcher_timeout" >> "$LOG"
