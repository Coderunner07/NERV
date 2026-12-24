#!/bin/bash
# Starts llama-server (127.0.0.1 only, low priority, 1 slot) and the watchdog.
set -euo pipefail
cd "$(dirname "$0")"
set -a; source ./config.env; set +a
mkdir -p run logs
model="models/$MODEL_FILE"
[ -e "$model" ] || [ ! -L "$model" ] || { echo "$model is on a disk that is not connected" >&2; exit 1; }
[ -f "$model" ] || { echo "missing $model - run ./install.sh" >&2; exit 1; }
if [ -f run/server.pid ] && ps -o command= -p "$(cat run/server.pid)" | grep -q llama-server; then
  if ps -o command= -p "$(cat run/server.pid)" | grep -qF -- "$model "; then
    echo "already running (pid $(cat run/server.pid))"; exit 0
  fi
  # one model at a time: swap, but never under a running agent
  if [ -f run/agent.pid ] && [ "$(cat run/agent.pid)" != "${AGENT_SWAP:-}" ] \
      && ps -o command= -p "$(cat run/agent.pid)" | grep -q agent.py; then
    echo "a different model is in use by a running agent; close it first" >&2; exit 1
  fi
  # server and watchdog only: the caller (an assistant swapping to the vision model) keeps running
  for pid in "$(cat run/watchdog.pid 2>/dev/null)" "$(cat run/server.pid)"; do
    [ -n "$pid" ] && ps -o command= -p "$pid" | grep -qE 'llama-server|watchdog.py' && kill "$pid"
  done
  for _ in $(seq 40); do kill -0 "$(cat run/server.pid)" 2>/dev/null || break; sleep 0.5; done
fi
vision=()
if [ -n "${MMPROJ_FILE:-}" ]; then
  [ -f "models/$MMPROJ_FILE" ] || { echo "missing models/$MMPROJ_FILE - run PROFILE=vision ./install.sh" >&2; exit 1; }
  vision=(--mmproj "models/$MMPROJ_FILE" --image-max-tokens 1024)
fi
python3 - <<'PY' || exit 1
import sys
from common import config, free_pct, game_running, pressure_level
c, free, level = config(), free_pct(), pressure_level()
if game_running(c["GAME_MATCH"]):
    sys.exit("a game is running, so the model stays unloaded; try again after you quit it")
if free < c["MIN_FREE_PCT_START"] or level >= 2:
    sys.exit(f"refusing to start: free {free}% (need {c['MIN_FREE_PCT_START']}%), pressure level {level} (need 1)")
PY
rm -f run/tripped
case "$PRIORITY" in background) prio=(taskpolicy -b);; *) prio=(nice -n 19);; esac
# --cache-ram 0: the default is an 8 GB host-memory prompt cache.
nohup "${prio[@]}" llama-server -m "$model" --alias local --host 127.0.0.1 --port "$PORT" \
  -c "$CTX" -np 1 -n 2048 -t "$THREADS" -ngl 99 -fa on -ctk "$KV_TYPE" -ctv "$KV_TYPE" \
  --cache-ram 0 --ctx-checkpoints "$CTX_CHECKPOINTS" -fit off -lm none --cors-origins localhost --jinja --reasoning off --no-ui --offline ${vision[@]+"${vision[@]}"} \
  > logs/server.log 2>&1 &
echo $! > run/server.pid
nohup python3 watchdog.py > /dev/null 2>&1 &
echo $! > run/watchdog.pid
for _ in $(seq 180); do
  curl -sf -m 2 "http://127.0.0.1:$PORT/health" >/dev/null && { echo "ready on 127.0.0.1:$PORT"; exit 0; }
  kill -0 "$(cat run/server.pid)" 2>/dev/null || break
  sleep 1
done
echo "server did not become ready:" >&2; tail -20 logs/server.log >&2; [ -f run/tripped ] && cat run/tripped >&2
./stop.sh; exit 1
