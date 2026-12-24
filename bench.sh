#!/bin/bash
# ./bench.sh            one cycle
# ./bench.sh 30         30-minute run
cd "$(dirname "$0")"
./start.sh || exit 1
exec caffeinate -i python3 bench.py --minutes "${1:-0}"
