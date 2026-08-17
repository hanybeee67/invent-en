#!/usr/bin/env bash
#
# Production entrypoint: runs the Streamlit UI and the POS API behind one port.
#
# Render exposes a single port per service, so Caddy reverse-proxies /api/* to
# uvicorn and everything else to Streamlit.
#
# What changed in v3
# ------------------
# The v2 script had no error handling and no supervision. If uvicorn failed to
# start, Caddy stayed up and happily returned 502 for every POS request, so
# Render's health check passed and nobody noticed the integration was down.
# Now any child process exiting brings the whole container down, which is what
# makes Render restart it and raise an alert.
#
set -euo pipefail

PORT="${PORT:-10000}"
API_PORT="${API_PORT:-8000}"
UI_PORT="${UI_PORT:-8501}"
CADDY_VERSION="${CADDY_VERSION:-2.8.4}"

log() { echo "[start] $*" >&2; }

# --- Caddy ---------------------------------------------------------------
# Downloaded on first boot and cached on the persistent disk when one is
# mounted, so later restarts do not depend on the network being reachable.
CADDY_CACHE_DIR="/data/bin"
if [ ! -d /data ]; then
    CADDY_CACHE_DIR="$(pwd)"
fi
mkdir -p "$CADDY_CACHE_DIR"
CADDY_BIN="$CADDY_CACHE_DIR/caddy"

if [ ! -x "$CADDY_BIN" ]; then
    log "downloading Caddy ${CADDY_VERSION}..."
    if ! curl -fsSL --retry 3 --retry-delay 2 \
        "https://github.com/caddyserver/caddy/releases/download/v${CADDY_VERSION}/caddy_${CADDY_VERSION}_linux_amd64.tar.gz" \
        | tar -xz -C "$CADDY_CACHE_DIR" caddy; then
        log "FATAL: could not download Caddy — refusing to start half a service."
        exit 1
    fi
    chmod +x "$CADDY_BIN"
fi

cat > Caddyfile <<CONFIG
:${PORT} {
    handle /api/* {
        reverse_proxy 127.0.0.1:${API_PORT}
    }
    handle {
        reverse_proxy 127.0.0.1:${UI_PORT}
    }
}
CONFIG

# --- Supervision ---------------------------------------------------------
pids=()

shutdown() {
    log "shutting down..."
    for pid in "${pids[@]}"; do
        kill "$pid" 2>/dev/null || true
    done
    wait 2>/dev/null || true
}
trap shutdown EXIT INT TERM

log "starting POS API on 127.0.0.1:${API_PORT}"
uvicorn api_server:app --host 127.0.0.1 --port "$API_PORT" &
pids+=($!)

log "starting Streamlit UI on 127.0.0.1:${UI_PORT}"
streamlit run app-en.py \
    --server.port "$UI_PORT" \
    --server.address 127.0.0.1 \
    --server.headless true \
    --server.enableCORS false \
    --server.enableXsrfProtection true \
    --browser.gatherUsageStats false &
pids+=($!)

log "starting Caddy on :${PORT}"
"$CADDY_BIN" run --config Caddyfile --adapter caddyfile &
pids+=($!)

# Exit as soon as *any* child dies, so a partially-broken container is
# replaced rather than left serving errors.
wait -n "${pids[@]}"
log "FATAL: a child process exited — bringing the container down for restart."
exit 1
