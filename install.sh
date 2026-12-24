#!/bin/bash
# Idempotent, no sudo. Installs llama.cpp and downloads + verifies the configured model.
set -euo pipefail
cd "$(dirname "$0")"
set -a; source ./config.env; set +a

command -v llama-server >/dev/null || brew install llama.cpp
mkdir -p models run logs
# put the `local-agent` command on PATH (symlink only, never replaces something else)
for bin in /opt/homebrew/bin "$HOME/.local/bin"; do
  [ -d "$bin" ] && [ -w "$bin" ] || continue
  if [ -L "$bin/local-agent" ] || [ ! -e "$bin/local-agent" ]; then ln -sfn "$PWD/local-agent" "$bin/local-agent"; fi
  break
done
python3 remind.py enable
if [ ! -x ocr ] && command -v swiftc >/dev/null; then swiftc -O ocr.swift -o ocr; fi   # text in screenshots
if [ ! -x render ] && command -v swiftc >/dev/null; then swiftc -O render.swift -o render; fi   # the browser
if [ ! -d vendor/pptx ] || [ ! -d vendor/openpyxl ]; then   # Sheets and Slides (both MIT), speed capped like the models
  python3 throttle.py 8091 $(( ${DOWNLOAD_RATE%M} * 1000000 )) & proxy=$!
  sleep 1
  HTTPS_PROXY=http://127.0.0.1:8091 python3 -m pip install -q --only-binary :all: --target vendor python-pptx==1.0.2 openpyxl==3.1.5
  kill $proxy
fi
fetch() {  # file url size sha256
  local f="models/$1"
  verify() { [ "$(stat -Lf %z "$1")" = "$2" ] && [ "$(shasum -a 256 "$1" | cut -d' ' -f1)" = "$3" ]; }
  if [ -L "$f" ] && [ ! -e "$f" ]; then echo "$f is on a disk that is not connected" >&2; exit 1; fi  # never download over the link
  if [ -f "$f" ] && verify "$f" "$3" "$4"; then echo "ok: $f already present and verified"; return; fi
  if [ ! -f "$f.part" ] || [ "$(stat -f %z "$f.part")" -lt "$3" ]; then
    curl -fL --retry 20 --retry-delay 10 --retry-all-errors -C - --limit-rate "$DOWNLOAD_RATE" -o "$f.part" "$2"
  fi
  verify "$f.part" "$3" "$4" || { echo "checksum/size mismatch, removing $f.part" >&2; rm -f "$f.part"; exit 1; }
  mv "$f.part" "$f"
  echo "ok: $f verified (size $3, sha256 $4)"
}
fetch "$MODEL_FILE" "$MODEL_URL" "$MODEL_SIZE" "$MODEL_SHA256"
if [ -n "${MMPROJ_FILE:-}" ]; then fetch "$MMPROJ_FILE" "$MMPROJ_URL" "$MMPROJ_SIZE" "$MMPROJ_SHA256"; fi
