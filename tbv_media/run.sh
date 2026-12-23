#!/bin/bash
set -e

eval "$(python3 - << 'PYEOF'
import json, os, shlex
opts = {}
if os.path.exists("/data/options.json"):
    try:
        opts = json.load(open("/data/options.json", encoding="utf-8"))
    except Exception:
        opts = {}
vals = {
    "TBV_EQ_KEY": str(opts.get("eq_key") or "").strip(),
}
for k, v in vals.items():
    print(f"export {k}={shlex.quote(v)}")
PYEOF
)"

export DENO_DIR="${DENO_DIR:-/opt/deno_cache}"
export BGUTIL_POT_URL="${BGUTIL_POT_URL:-http://127.0.0.1:4416}"
mkdir -p /tmp/tbv_media_cache/art /tmp/tbv_media_cache/hls /tmp/tbv_media_cache/hls_audio /tmp/tbv_media_cache/transcode

POT_PID=""
if [ -f "/opt/bgutil-pot/server/src/main.ts" ]; then
    echo "[TBV Media v2.6.0] Starting bgutil-pot server on 127.0.0.1:4416..."
    (
        cd /opt/bgutil-pot/server/node_modules && \
        exec /usr/local/bin/deno run --allow-env --allow-net --allow-ffi=. --allow-read=. \
            ../src/main.ts --host 127.0.0.1 --port 4416
    ) &
    POT_PID=$!
    for _ in 1 2 3 4 5; do
        if curl -fsS http://127.0.0.1:4416/ping >/dev/null 2>&1; then
            break
        fi
        sleep 1
    done
fi

echo "[TBV Media v2.6.0] Starting TBV Media server..."
python3 /app/app.py &
APP_PID=$!

STOPPING=0
cleanup() {
    STOPPING=1
    echo "[TBV Media v2.6.0] Stopping TBV Media & bgutil-pot gracefully..."
    kill -TERM "$APP_PID" 2>/dev/null || true
    [ -n "$POT_PID" ] && kill -TERM "$POT_PID" 2>/dev/null || true
    wait "$APP_PID" 2>/dev/null || true
    [ -n "$POT_PID" ] && wait "$POT_PID" 2>/dev/null || true
    exit 0
}
trap cleanup TERM INT

set +e
if [ -n "$POT_PID" ]; then
    wait -n "$APP_PID" "$POT_PID"
else
    wait "$APP_PID"
fi
EXIT_CODE=$?
set -e

if [ "$STOPPING" -eq 0 ]; then
    echo "[TBV Media v2.6.0] Child process exited (code ${EXIT_CODE}) — shutting down remaining process..."
    kill -TERM "$APP_PID" 2>/dev/null || true
    [ -n "$POT_PID" ] && kill -TERM "$POT_PID" 2>/dev/null || true
    wait "$APP_PID" 2>/dev/null || true
    [ -n "$POT_PID" ] && wait "$POT_PID" 2>/dev/null || true
    exit "${EXIT_CODE:-1}"
fi
