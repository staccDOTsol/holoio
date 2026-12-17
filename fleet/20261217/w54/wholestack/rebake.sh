#!/usr/bin/env bash
# wholestack/rebake.sh — refresh repos at HEAD, apply aichat.fyi surface overlay,
# run syntax/tests where feasible, probe aichat.fyi read-only, emit report.
# No live deployment, no paid POST calls, no traffic interception.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

NODE_BIN="${NODE_BIN:-/opt/node-v24.11.1-linux-x64/bin/node}"
[ -x "$NODE_BIN" ] || NODE_BIN="$(command -v node)"
NPM_BIN="${NPM_BIN:-/opt/node-v24.11.1-linux-x64/bin/npm}"
[ -x "$NPM_BIN" ] || NPM_BIN="$(command -v npm)"
PY="${PY:-/root/holoio/.venv/bin/python}"
[ -x "$PY" ] || PY="$(command -v python3)"
export PATH="$(dirname "$NODE_BIN"):$PATH"

OUT="$ROOT/wholestack/out"
LOGS="$OUT/logs"
mkdir -p "$OUT" "$LOGS" "$ROOT/results" "$ROOT/artifacts" "$ROOT/docs"
: > "$OUT/syntax_results.tsv"
: > "$OUT/test_results.tsv"

log() { printf '[rebake] %s\n' "$*"; }

# ---------------------------------------------------------------- 1) repos at HEAD
log "refreshing openzoo-src at GitHub HEAD"
REFRESH_STATUS="unknown"
if [ -d "$ROOT/openzoo-src/.git" ]; then
  if timeout 60 git -C "$ROOT/openzoo-src" fetch --depth 1 origin main >"$LOGS/git_fetch.log" 2>&1; then
    git -C "$ROOT/openzoo-src" reset --hard FETCH_HEAD >>"$LOGS/git_fetch.log" 2>&1
    REFRESH_STATUS="refreshed_to_origin_main"
  else
    REFRESH_STATUS="offline_kept_existing_head"
    log "fetch failed/offline; keeping existing openzoo-src HEAD"
  fi
else
  if timeout 120 git clone --depth 1 https://github.com/staccDOTsol/openzoo.git "$ROOT/openzoo-src" >"$LOGS/git_fetch.log" 2>&1; then
    REFRESH_STATUS="cloned_origin_main"
  else
    REFRESH_STATUS="clone_failed_offline"
    log "clone failed; continuing without openzoo-src"
  fi
fi
HEAD_SHA="$(git -C "$ROOT/openzoo-src" rev-parse HEAD 2>/dev/null || echo unknown)"
{
  echo "refresh_status=$REFRESH_STATUS"
  echo "head=$HEAD_SHA"
} > "$OUT/git_refresh.env"
log "openzoo HEAD $HEAD_SHA ($REFRESH_STATUS)"

# ---------------------------------------------------------------- 2) overlay
log "applying aichat.fyi surface overlay"
if "$PY" "$ROOT/wholestack/apply_overlay.py" --root "$ROOT" >"$LOGS/overlay.log" 2>&1; then
  log "overlay applied: $(cat "$LOGS/overlay.log")"
else
  log "overlay FAILED: see $LOGS/overlay.log"
  cat "$LOGS/overlay.log" >&2
  exit 1
fi

# ---------------------------------------------------------------- 3) syntax checks
check_syntax() {
  local rel="$1" rc=0
  if [ ! -f "$ROOT/$rel" ]; then
    rc=127
  else
    "$NODE_BIN" --check "$ROOT/$rel" >/dev/null 2>>"$LOGS/syntax_stderr.log" || rc=$?
  fi
  printf '%s\t%s\n' "$rel" "$rc" >> "$OUT/syntax_results.tsv"
}

SYNTAX_FILES=(
  openzoo-src/bin/openzoo.js
  openzoo-src/bin/claude-zoo.js
  openzoo-src/bin/cursor-backend.js
  openzoo-src/lib/grokui.mjs
  openzoo-src/lib/grokbotAccount.js
  openzoo-src/lib/grokbotDesktop.js
  openzoo-src/lib/grokbotFetch.js
  openzoo-src/lib/grokbotUploads.js
  openzoo-src/lib/grokbotweb.js
  openzoo-src/lib/grokbotweb-shim.js
  openzoo-src/lib/mcp.js
  openzoo-src/lib/mcphttp.js
  openzoo-src/lib/mcpbridge.js
  openzoo-src/lib/config.js
  openzoo-src/lib/proxy.js
  openzoo-src/lib/models.js
  openzoo-src/grokbot-app/main.js
  openzoo-src/grokbot-app/preload.js
  openzoo-src/grokui-app/main.js
  openzoo-src/grokui-app/preload.js
  openzoo-src/launcher/main.cjs
  openzoo-src/launcher/runtime.cjs
  openzoo-src/launcher/test.cjs
  openzoo-src/extension/content.js
  openzoo-src/paperclip-adapter/index.js
  openzoo-src/paperclip-adapter/ui-parser.cjs
  grokbot-desktop/main.js
  grokbot-desktop/preload.js
  grokbot-desktop/lib/shell-config.js
)
log "syntax checks (${#SYNTAX_FILES[@]} files)"
: > "$LOGS/syntax_stderr.log"
for f in "${SYNTAX_FILES[@]}"; do check_syntax "$f"; done

# ---------------------------------------------------------------- 4) tests where feasible
run_test() {
  local name="$1" note="$2"; shift 2
  local logf="$LOGS/${name}.log" rc=0
  if timeout 180 "$@" >"$logf" 2>&1; then rc=0; else rc=$?; fi
  printf '%s\t%s\t%s\t%s\n' "$name" "$rc" "$logf" "$note" >> "$OUT/test_results.tsv"
  log "test $name rc=$rc"
}

log "running grokbot-desktop tests (no deps required)"
run_test grokbot_desktop_tests "node --test grokbot-desktop/test/*.test.js" \
  "$NODE_BIN" --test "$ROOT/grokbot-desktop/test/shell-config.test.js"

if [ -d "$ROOT/openzoo-src/launcher" ]; then
  log "running openzoo launcher tests (no node_modules required)"
  run_test openzoo_launcher_tests "node --test launcher/test.cjs chat-visibility.test.cjs lifecycle.test.cjs" \
    "$NODE_BIN" --test "$ROOT/openzoo-src/launcher/test.cjs" "$ROOT/openzoo-src/launcher/chat-visibility.test.cjs" "$ROOT/openzoo-src/launcher/lifecycle.test.cjs"
fi

if [ -d "$ROOT/openzoo-src/node_modules" ] && [ "${RUN_OPENZOO_TESTS:-1}" = "1" ]; then
  log "running focused grokui/grokbot tests (node_modules present)"
  FOCUSED=()
  for t in test/grokbot-desktop.test.js test/grokbot-account.test.js test/grokbot-quit.test.js test/grokbot-spend-chip.test.js; do
    [ -f "$ROOT/openzoo-src/$t" ] && FOCUSED+=("$ROOT/openzoo-src/$t")
  done
  for t in "$ROOT"/openzoo-src/test/grokui*.test.js; do
    [ -f "$t" ] && FOCUSED+=("$t")
  done
  if [ "${#FOCUSED[@]}" -gt 0 ]; then
    run_test openzoo_focused_grokui_grokbot_tests "node --test focused grokui/grokbot tests" \
      "$NODE_BIN" --test "${FOCUSED[@]}"
  fi
  if [ "${RUN_OPENZOO_FULL_TESTS:-1}" = "1" ]; then
    log "running openzoo full npm test (upstream known environmental failures possible)"
    run_test openzoo_full_tests "node --test test/*.test.js in openzoo-src" \
      bash -c "cd '$ROOT/openzoo-src' && '$NODE_BIN' --test test/*.test.js"
  fi
else
  printf 'openzoo_full_tests\t-1\t\t%s\n' "skipped: openzoo-src/node_modules absent or RUN_OPENZOO_TESTS=0" >> "$OUT/test_results.tsv"
fi

# ---------------------------------------------------------------- 5) read-only live probe
log "probing aichat.fyi (read-only GETs; no POST)"
"$PY" "$ROOT/wholestack/probe_surface.py" --out "$OUT/surface_probe.json" >"$LOGS/probe.log" 2>&1 || true
cat "$LOGS/probe.log" || true

# ---------------------------------------------------------------- 6) report
log "emitting results/wholestack_rebake_report.json"
"$PY" "$ROOT/wholestack/emit_report.py" "$ROOT"
log "done"
