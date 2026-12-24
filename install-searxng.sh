#!/bin/bash
# Optional: your own metasearch engine on 127.0.0.1 only. No sudo, everything stays in ./searxng.
set -euo pipefail
cd "$(dirname "$0")"
set -a; source ./config.env; set +a
dir="$PWD/searxng"; mkdir -p "$dir" run logs
if [ ! -f "$dir/src/searx/webapp.py" ]; then
  curl -fL --retry 5 --limit-rate "$DOWNLOAD_RATE" -o "$dir/src.tar.gz" \
    https://github.com/searxng/searxng/archive/refs/heads/master.tar.gz
  mkdir -p "$dir/src" && tar -xzf "$dir/src.tar.gz" -C "$dir/src" --strip-components 1
fi
[ -x "$dir/venv/bin/python" ] || python3 -m venv "$dir/venv"
rate=$(( ${DOWNLOAD_RATE%M} * 1048576 ))
python3 throttle.py 8090 "$rate" & proxy=$!
trap 'kill $proxy 2>/dev/null || true' EXIT
sleep 1
HTTPS_PROXY=http://127.0.0.1:8090 "$dir/venv/bin/python" -m pip install -q --disable-pip-version-check \
  -r "$dir/src/requirements.txt"
if [ ! -f "$dir/settings.yml" ]; then
  umask 077
  cat > "$dir/settings.yml" <<YML
use_default_settings: true
general: {instance_name: "local-agent search"}
server:
  secret_key: "$(openssl rand -hex 32)"
  bind_address: "127.0.0.1"
  port: $SEARX_PORT
  limiter: false
  public_instance: false
search:
  formats: [html, json]
YML
fi
echo "ok: SearXNG installed; the assistant starts it when it searches"
