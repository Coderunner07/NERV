#!/bin/bash
# Stops only the processes this folder started (by pidfile, verified by command line).
cd "$(dirname "$0")"
for pair in agent:agent.py watchdog:watchdog.py server:llama-server searxng:searx.webapp; do
  f="run/${pair%:*}.pid"
  [ -f "$f" ] || continue
  pid=$(cat "$f")
  if ps -o command= -p "$pid" 2>/dev/null | grep -q "${pair#*:}"; then
    kill "$pid"
    for _ in $(seq 20); do kill -0 "$pid" 2>/dev/null || break; sleep 0.5; done
    kill -0 "$pid" 2>/dev/null && kill -9 "$pid"
    echo "stopped ${pair%:*} (pid $pid)"
  fi
  rm -f "$f"
done
