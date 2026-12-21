#!/bin/bash
set -e

OPTS="/data/options.json"
eval "$(python3 - << 'PYEOF'
import json, os, shlex
opts = {}
if os.path.exists("/data/options.json"):
    try:
        opts = json.load(open("/data/options.json", encoding="utf-8"))
    except Exception:
        opts = {}
vals = {
    "NVR_REC_DIR": str(opts.get("storage_dir") or "/media/tbv_nvr"),
    "TELEGRAM_BOT_TOKEN": str(opts.get("telegram_bot_token") or ""),
    "TELEGRAM_CHAT_ID": str(opts.get("telegram_chat_id") or ""),
    "AUTO_DL_MODELS": "true" if opts.get("auto_download_ai_models", True) else "false",
    "GO2RTC_API_PORT": str(opts.get("go2rtc_api_port") or 1984),
    "GO2RTC_RTSP_PORT": str(opts.get("go2rtc_rtsp_port") or 8554),
}
for k, v in vals.items():
    print(f"export {k}={shlex.quote(v)}")
PYEOF
)"

export NVR_DATA_DIR="/data/nvr_data"
export AI_PYTHON_BIN="/usr/local/bin/python3"
export NVR_BIND_HOST="0.0.0.0"
export NVR_PORT="3033"
export NVR_STANDALONE_HA="1"

MODEL_DIR="$NVR_DATA_DIR/models"
mkdir -p "$NVR_DATA_DIR" "$MODEL_DIR" "$NVR_DATA_DIR/ai_faces" "$NVR_REC_DIR"

if [ "$AUTO_DL_MODELS" = "true" ]; then
    if [ ! -s "$MODEL_DIR/yolov8n.onnx" ] || [ "$(wc -c < "$MODEL_DIR/yolov8n.onnx")" -lt 5000000 ]; then
        echo "[TBV NVR] Downloading YOLOv8n ONNX model (~12.8 MB)..."
        curl -fL --retry 3 -o "$MODEL_DIR/yolov8n.onnx" "https://huggingface.co/Kalray/yolov8/resolve/main/yolov8n.onnx" || true
    fi
    if [ ! -s "$MODEL_DIR/face_detection_yunet_2023mar.onnx" ] || [ "$(wc -c < "$MODEL_DIR/face_detection_yunet_2023mar.onnx")" -lt 100000 ]; then
        echo "[TBV NVR] Downloading YuNet face detector (~230 KB)..."
        curl -fL --retry 3 -o "$MODEL_DIR/face_detection_yunet_2023mar.onnx" "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx" || true
    fi
    if [ ! -s "$MODEL_DIR/face_recognition_sface_2021dec.onnx" ] || [ "$(wc -c < "$MODEL_DIR/face_recognition_sface_2021dec.onnx")" -lt 10000000 ]; then
        echo "[TBV NVR] Downloading SFace recognizer (~37 MB)..."
        curl -fL --retry 3 -o "$MODEL_DIR/face_recognition_sface_2021dec.onnx" "https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx" || true
    fi
fi

GO2RTC_CFG="$NVR_DATA_DIR/go2rtc.yaml"
if [ ! -f "$GO2RTC_CFG" ]; then
    cat > "$GO2RTC_CFG" <<EOF
api:
  listen: ":${GO2RTC_API_PORT}"
rtsp:
  listen: ":${GO2RTC_RTSP_PORT}"
EOF
fi

echo "[TBV NVR] Starting go2rtc on :${GO2RTC_API_PORT} / RTSP :${GO2RTC_RTSP_PORT}..."
/usr/local/bin/go2rtc -config "$GO2RTC_CFG" &
GO2RTC_PID=$!
sleep 1

echo "[TBV NVR] Starting TBV NVR AI v3.0.2 on 0.0.0.0:${NVR_PORT} (Data: ${NVR_DATA_DIR}, Rec: ${NVR_REC_DIR})..."
node /app/nvr_server.js &
NODE_PID=$!

STOPPING=0
cleanup() {
    STOPPING=1
    echo "[TBV NVR] Stopping TBV NVR AI & go2rtc gracefully..."
    kill -TERM "$NODE_PID" 2>/dev/null || true
    kill -TERM "$GO2RTC_PID" 2>/dev/null || true
    wait "$NODE_PID" 2>/dev/null || true
    wait "$GO2RTC_PID" 2>/dev/null || true
    exit 0
}
trap cleanup TERM INT

set +e
wait -n "$NODE_PID" "$GO2RTC_PID"
EXIT_CODE=$?
set -e
if [ "$STOPPING" -eq 0 ]; then
    echo "[TBV NVR] Child process exited (code ${EXIT_CODE}) — shutting down remaining process..."
    kill -TERM "$NODE_PID" "$GO2RTC_PID" 2>/dev/null || true
    wait "$NODE_PID" 2>/dev/null || true
    wait "$GO2RTC_PID" 2>/dev/null || true
    exit "${EXIT_CODE:-1}"
fi
