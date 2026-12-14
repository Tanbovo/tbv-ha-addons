#!/opt/tbv-ai/bin/python
# -*- coding: utf-8 -*-
"""
TBV NVR AI Worker v3.0
- Tầng 1: Lọc chuyển động OpenCV siêu nhẹ (~2ms) -> đứng yên thì AI nghỉ (0% CPU).
- Tầng 2: YOLOv8n ONNX (~80ms) nhận diện Người, Xe máy/Xe đạp, Ô tô/Xe tải, Chó/Mèo.
- Tùy chọn bật/tắt độc lập:
  + Vùng báo động (Zone / ROI đa giác theo từng camera)
  + Nhận diện Khuôn mặt (Người nhà vs Người lạ — OpenCV YuNet + SFace ONNX, chỉ chạy khi thấy Người)
  + Cảnh báo Lảng vảng (Loitering — đứng liên tục quá X giây)
"""
import sys
import os
import json
import time
import urllib.request
import numpy as np
import cv2
import onnxruntime as ort

MODEL_PATH = os.environ.get("TBV_AI_MODEL", "/var/www/iot-mail/nvr_data/models/yolov8n.onnx")
MODELS_DIR = os.path.dirname(MODEL_PATH)
YUNET_PATH = os.environ.get("TBV_YUNET_MODEL", os.path.join(MODELS_DIR, "face_detection_yunet_2023mar.onnx"))
SFACE_PATH = os.environ.get("TBV_SFACE_MODEL", os.path.join(MODELS_DIR, "face_recognition_sface_2021dec.onnx"))
FACES_DB_PATH = os.environ.get("TBV_FACES_DB", "/var/www/iot-mail/nvr_data/ai_faces.json")
ORT_THREADS = int(os.environ.get("TBV_AI_THREADS", "2"))

CLASS_META = {
    0:  {"group": "person",  "vi": "Người",   "draw": "Nguoi",  "color": (60, 60, 244)},
    1:  {"group": "bike",    "vi": "Xe đạp",  "draw": "Xe dap", "color": (11, 158, 245)},
    2:  {"group": "car",     "vi": "Ô tô",    "draw": "O to",   "color": (248, 189, 56)},
    3:  {"group": "bike",    "vi": "Xe máy",  "draw": "Xe may", "color": (11, 158, 245)},
    5:  {"group": "car",     "vi": "Xe buýt", "draw": "Xe bus", "color": (248, 189, 56)},
    7:  {"group": "car",     "vi": "Xe tải",  "draw": "Xe tai", "color": (248, 189, 56)},
    15: {"group": "pet",     "vi": "Mèo",     "draw": "Meo",    "color": (129, 185, 16)},
    16: {"group": "pet",     "vi": "Chó",     "draw": "Cho",    "color": (129, 185, 16)},
}

session = None
input_name = None
prev_gray_by_cam = {}

# Face Recognition runtime (lazy-loaded when models exist)
face_detector = None
face_recognizer = None
face_ready = False
face_err = ""
known_faces = []  # [{"id": str, "name": str, "feat": np.ndarray(1, 128)}]

# Loitering tracker: cam_id -> {"first_ts": float, "last_seen_ts": float}
loiter_state_by_cam = {}


def emit(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def strip_vi(text):
    s = str(text or "")
    rep = {
        "à":"a","á":"a","ạ":"a","ả":"a","ã":"a","â":"a","ầ":"a","ấ":"a","ậ":"a","ẩ":"a","ẫ":"a","ă":"a","ằ":"a","ắ":"a","ặ":"a","ẳ":"a","ẵ":"a",
        "è":"e","é":"e","ẹ":"e","ẻ":"e","ẽ":"e","ê":"e","ề":"e","ế":"e","ệ":"e","ể":"e","ễ":"e",
        "ì":"i","í":"i","ị":"i","ỉ":"i","ĩ":"i",
        "ò":"o","ó":"o","ọ":"o","ỏ":"o","õ":"o","ô":"o","ồ":"o","ố":"o","ộ":"o","ổ":"o","ỗ":"o","ơ":"o","ờ":"o","ớ":"o","ợ":"o","ở":"o","ỡ":"o",
        "ù":"u","ú":"u","ụ":"u","ủ":"u","ũ":"u","ư":"u","ừ":"u","ứ":"u","ự":"u","ử":"u","ữ":"u",
        "ỳ":"y","ý":"y","ỵ":"y","ỷ":"y","ỹ":"y","đ":"d",
        "À":"A","Á":"A","Ạ":"A","Ả":"A","Ã":"A","Â":"A","Ầ":"A","Ấ":"A","Ậ":"A","Ẩ":"A","Ẫ":"A","Ă":"A","Ằ":"A","Ắ":"A","Ặ":"A","Ẳ":"A","Ẵ":"A",
        "È":"E","É":"E","Ẹ":"E","Ẻ":"E","Ẽ":"E","Ê":"E","Ề":"E","Ế":"E","Ệ":"E","Ể":"E","Ễ":"E",
        "Ì":"I","Í":"I","Ị":"I","Ỉ":"I","Ĩ":"I",
        "Ò":"O","Ó":"O","Ọ":"O","Ỏ":"O","Õ":"O","Ô":"O","Ồ":"O","Ố":"O","Ộ":"O","Ổ":"O","Ỗ":"O","Ơ":"O","Ờ":"O","Ớ":"O","Ợ":"O","Ở":"O","Ỡ":"O",
        "Ù":"U","Ú":"U","Ụ":"U","Ủ":"U","Ũ":"U","Ư":"U","Ừ":"U","Ứ":"U","Ự":"U","Ử":"U","Ữ":"U",
        "Ỳ":"Y","Ý":"Y","Ỵ":"Y","Ỷ":"Y","Ỹ":"Y","Đ":"D",
    }
    return "".join(rep.get(c, c) for c in s)


def init_model():
    global session, input_name
    if not os.path.exists(MODEL_PATH):
        raise FileNotFoundError(f"Không tìm thấy model AI tại {MODEL_PATH}")
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = max(1, min(4, ORT_THREADS))
    opts.inter_op_num_threads = 1
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    session = ort.InferenceSession(MODEL_PATH, sess_options=opts, providers=["CPUExecutionProvider"])
    input_name = session.get_inputs()[0].name
    dummy = np.zeros((1, 3, 640, 640), dtype=np.float32)
    session.run(None, {input_name: dummy})


def init_face_models():
    global face_detector, face_recognizer, face_ready, face_err
    face_ready = False
    face_err = ""
    if not hasattr(cv2, "FaceDetectorYN") or not hasattr(cv2, "FaceRecognizerSF"):
        face_err = f"OpenCV {cv2.__version__} chưa hỗ trợ FaceDetectorYN/FaceRecognizerSF (cần >= 4.7)"
        return False
    if not os.path.exists(YUNET_PATH) or not os.path.exists(SFACE_PATH):
        face_err = "Chưa có model YuNet/SFace ONNX trong nvr_data/models/"
        return False
    try:
        face_detector = cv2.FaceDetectorYN.create(YUNET_PATH, "", (320, 320), 0.72, 0.3, 50)
        face_recognizer = cv2.FaceRecognizerSF.create(SFACE_PATH, "")
        face_ready = True
        reload_known_faces()
        return True
    except Exception as e:
        face_err = str(e)
        face_ready = False
        return False


def reload_known_faces():
    global known_faces
    loaded = []
    if os.path.exists(FACES_DB_PATH):
        try:
            arr = json.loads(open(FACES_DB_PATH, "r", encoding="utf-8").read())
            if isinstance(arr, list):
                for item in arr:
                    emb = item.get("embedding")
                    if isinstance(emb, list) and len(emb) >= 64:
                        vec = np.array(emb, dtype=np.float32).reshape(1, -1)
                        loaded.append({
                            "id": str(item.get("id") or ""),
                            "name": str(item.get("name") or "Người nhà"),
                            "feat": vec
                        })
        except Exception:
            pass
    known_faces = loaded
    return len(known_faces)


def extract_face_from_image(img_path):
    """Phát hiện khuôn mặt rõ nhất trong ảnh upload, trả embedding 128-d và khung cắt mặt."""
    if not face_ready:
        if not init_face_models():
            return False, None, None, face_err or "Model khuôn mặt chưa sẵn sàng"
    img = cv2.imread(img_path)
    if img is None:
        return False, None, None, "Không đọc được file ảnh"
    h, w = img.shape[:2]
    # Thu nhỏ nhẹ nếu ảnh quá lớn để YuNet ổn định và nhanh
    if max(h, w) > 1280:
        r = 1280.0 / float(max(h, w))
        img = cv2.resize(img, (int(round(w * r)), int(round(h * r))), interpolation=cv2.INTER_AREA)
        h, w = img.shape[:2]
    face_detector.setInputSize((w, h))
    _, faces = face_detector.detect(img)
    if faces is None or len(faces) == 0:
        return False, None, None, "Không tìm thấy khuôn mặt rõ trong ảnh! Hãy chọn ảnh chính diện, đủ sáng."
    # Chọn khuôn mặt có diện tích lớn nhất
    best = max(faces, key=lambda f: float(f[2]) * float(f[3]))
    aligned = face_recognizer.alignCrop(img, best)
    feat = face_recognizer.feature(aligned)
    x, y, fw, fh = [int(round(v)) for v in best[:4]]
    return True, feat.flatten().tolist(), [x, y, fw, fh], ""


def match_face_in_person_crop(img, person_box, cos_thresh=0.38):
    """Cắt vùng Người từ khung hình camera, chạy YuNet + SFace đối chiếu với danh sách Người nhà."""
    if not face_ready or not known_faces:
        return None
    h, w = img.shape[:2]
    x1, y1, x2, y2 = person_box
    pw = max(1, x2 - x1)
    ph = max(1, y2 - y1)
    # Nới biên nhẹ vùng đầu/thân trên (65% phía trên của khung người) để bắt rõ mặt
    cx1 = max(0, int(x1 - pw * 0.15))
    cy1 = max(0, int(y1 - ph * 0.10))
    cx2 = min(w, int(x2 + pw * 0.15))
    cy2 = min(h, int(y1 + ph * 0.68))
    if (cx2 - cx1) < 36 or (cy2 - cy1) < 36:
        return None
    crop = img[cy1:cy2, cx1:cx2]
    ch, cw = crop.shape[:2]
    # Phóng nhẹ nếu ảnh cắt quá nhỏ (nhưng không quá 640)
    scale = 1.0
    if max(ch, cw) < 180:
        scale = 240.0 / float(max(ch, cw))
        crop = cv2.resize(crop, (int(round(cw * scale)), int(round(ch * scale))), interpolation=cv2.INTER_CUBIC)
        ch, cw = crop.shape[:2]
    face_detector.setInputSize((cw, ch))
    _, faces = face_detector.detect(crop)
    if faces is None or len(faces) == 0:
        return {"detected": False, "matched": False, "name": "", "score": 0.0}
    best_face = max(faces, key=lambda f: float(f[2]) * float(f[3]))
    aligned = face_recognizer.alignCrop(crop, best_face)
    feat = face_recognizer.feature(aligned)
    best_name = ""
    best_sim = -1.0
    for kf in known_faces:
        sim = float(face_recognizer.match(feat, kf["feat"], cv2.FaceRecognizerSF_FR_COSINE))
        if sim > best_sim:
            best_sim = sim
            best_name = kf["name"]
    matched = best_sim >= cos_thresh
    return {
        "detected": True,
        "matched": matched,
        "name": best_name if matched else "",
        "score": round(max(0.0, best_sim), 3)
    }


def fetch_frame(url, timeout=4.0):
    req = urllib.request.Request(url, headers={"User-Agent": "TBV-NVR-AI/3.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
    if not data or len(data) < 512:
        return None
    arr = np.frombuffer(data, dtype=np.uint8)
    return cv2.imdecode(arr, cv2.IMREAD_COLOR)


def check_motion_stage1(cam_id, img, min_ratio=0.004):
    small = cv2.resize(img, (320, 180), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (9, 9), 0)

    prev = prev_gray_by_cam.get(cam_id)
    prev_gray_by_cam[cam_id] = gray
    if prev is None:
        return False, 0.0, None

    diff = cv2.absdiff(prev, gray)
    _, thresh = cv2.threshold(diff, 22, 255, cv2.THRESH_BINARY)
    changed = int(np.count_nonzero(thresh))
    ratio = changed / float(320 * 180)
    if ratio < min_ratio:
        return False, ratio, None
    kernel = np.ones((7, 7), np.uint8)
    motion_mask = cv2.dilate(thresh, kernel, iterations=2)
    return True, ratio, motion_mask


def filter_moving_detections(dets, img_shape, motion_mask):
    if motion_mask is None or not dets:
        return dets
    h, w = img_shape[:2]
    mh, mw = motion_mask.shape[:2]
    sx = mw / float(max(1, w))
    sy = mh / float(max(1, h))
    moving = []
    for d in dets:
        x1, y1, x2, y2 = d["box"]
        mx1 = max(0, min(mw - 1, int(x1 * sx)))
        my1 = max(0, min(mh - 1, int(y1 * sy)))
        mx2 = max(mx1 + 1, min(mw, int(np.ceil(x2 * sx))))
        my2 = max(my1 + 1, min(mh, int(np.ceil(y2 * sy))))
        roi = motion_mask[my1:my2, mx1:mx2]
        area = max(1, (mx2 - mx1) * (my2 - my1))
        moved_px = int(np.count_nonzero(roi))
        overlap_ratio = moved_px / float(area)
        if moved_px >= 10 and overlap_ratio >= 0.012:
            moving.append(d)
    return moving


def filter_by_zone(dets, img_shape, zone_points):
    """Chỉ giữ đối tượng có tâm đáy (chân/bánh) hoặc tâm khung nằm trong đa giác ROI."""
    if not zone_points or len(zone_points) < 3 or not dets:
        return dets
    h, w = img_shape[:2]
    poly = np.array([[int(round(p[0] * w)), int(round(p[1] * h))] for p in zone_points], dtype=np.int32)
    kept = []
    for d in dets:
        x1, y1, x2, y2 = d["box"]
        # Kiểm tra cả tâm đáy (chân người / bánh xe) và tâm giữa khung
        cx = (x1 + x2) * 0.5
        by = y1 + (y2 - y1) * 0.88
        cy = (y1 + y2) * 0.5
        if cv2.pointPolygonTest(poly, (float(cx), float(by)), False) >= 0 or \
           cv2.pointPolygonTest(poly, (float(cx), float(cy)), False) >= 0:
            kept.append(d)
    return kept


def letterbox_640(img):
    h, w = img.shape[:2]
    scale = min(640.0 / w, 640.0 / h)
    nw, nh = int(round(w * scale)), int(round(h * scale))
    resized = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_LINEAR)
    pad_x = (640 - nw) // 2
    pad_y = (640 - nh) // 2
    canvas = np.full((640, 640, 3), 114, dtype=np.uint8)
    canvas[pad_y:pad_y + nh, pad_x:pad_x + nw] = resized
    rgb = cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB)
    blob = rgb.astype(np.float32) / 255.0
    blob = np.transpose(blob, (2, 0, 1))[np.newaxis, ...]
    return blob, scale, pad_x, pad_y


def run_yolo(img, enabled_groups, conf_thresh=0.50):
    t0 = time.perf_counter()
    h, w = img.shape[:2]
    blob, scale, pad_x, pad_y = letterbox_640(img)
    outputs = session.run(None, {input_name: blob})
    infer_ms = round((time.perf_counter() - t0) * 1000.0, 1)

    preds = outputs[0][0].T
    boxes_xywh = preds[:, :4]
    class_scores = preds[:, 4:]

    allowed_ids = [cid for cid, meta in CLASS_META.items() if meta["group"] in enabled_groups]
    if not allowed_ids:
        return [], infer_ms

    sub_scores = class_scores[:, allowed_ids]
    best_local_idx = np.argmax(sub_scores, axis=1)
    best_scores = sub_scores[np.arange(len(preds)), best_local_idx]

    keep = best_scores >= conf_thresh
    if not np.any(keep):
        return [], infer_ms

    filt_boxes = boxes_xywh[keep]
    filt_scores = best_scores[keep]
    filt_cids = [allowed_ids[i] for i in best_local_idx[keep]]

    nms_boxes = []
    nms_scores = []
    candidates = []
    for (cx, cy, bw, bh), sc, cid in zip(filt_boxes, filt_scores, filt_cids):
        x1 = int(max(0, min(w - 1, (cx - bw * 0.5 - pad_x) / scale)))
        y1 = int(max(0, min(h - 1, (cy - bh * 0.5 - pad_y) / scale)))
        x2 = int(max(0, min(w - 1, (cx + bw * 0.5 - pad_x) / scale)))
        y2 = int(max(0, min(h - 1, (cy + bh * 0.5 - pad_y) / scale)))
        if (x2 - x1) < 12 or (y2 - y1) < 12:
            continue
        nms_boxes.append([x1, y1, x2 - x1, y2 - y1])
        nms_scores.append(float(sc))
        candidates.append((cid, float(sc), x1, y1, x2, y2))

    if not nms_boxes:
        return [], infer_ms

    idxs = cv2.dnn.NMSBoxes(nms_boxes, nms_scores, conf_thresh, 0.45)
    results = []
    if len(idxs) > 0:
        for raw_i in np.array(idxs).flatten().tolist():
            cid, sc, x1, y1, x2, y2 = candidates[raw_i]
            meta = CLASS_META[cid]
            results.append({
                "classId": cid,
                "group": meta["group"],
                "label": meta["vi"],
                "draw": meta["draw"],
                "score": round(sc, 3),
                "box": [x1, y1, x2, y2],
                "color": meta["color"]
            })
    results.sort(key=lambda d: d["score"], reverse=True)
    return results[:12], infer_ms


def annotate_and_save(img, detections, out_path, stamp_text="", zone_points=None):
    canvas = img.copy()
    h, w = canvas.shape[:2]
    if w > 1280:
        r = 1280.0 / w
        canvas = cv2.resize(canvas, (1280, int(round(h * r))), interpolation=cv2.INTER_AREA)
        sx, sy = r, r
    else:
        sx, sy = 1.0, 1.0

    ch, cw = canvas.shape[:2]
    thick = max(2, int(round(cw / 420.0)))
    font_scale = max(0.52, min(0.85, cw / 1100.0))

    # Vẽ viền vùng báo động (nếu bật)
    if zone_points and len(zone_points) >= 3:
        poly = np.array([[int(round(p[0] * cw)), int(round(p[1] * ch))] for p in zone_points], dtype=np.int32)
        overlay = canvas.copy()
        cv2.fillPoly(overlay, [poly], (245, 158, 11))
        cv2.addWeighted(overlay, 0.14, canvas, 0.86, 0, canvas)
        cv2.polylines(canvas, [poly], True, (56, 189, 248), 2, cv2.LINE_AA)

    for d in detections:
        x1 = int(round(d["box"][0] * sx))
        y1 = int(round(d["box"][1] * sy))
        x2 = int(round(d["box"][2] * sx))
        y2 = int(round(d["box"][3] * sy))
        col = tuple(d["color"])
        cv2.rectangle(canvas, (x1, y1), (x2, y2), col, thick)
        tag = f'{d["draw"]} {int(round(d["score"] * 100))}%'
        (tw, th), _ = cv2.getTextSize(tag, cv2.FONT_HERSHEY_SIMPLEX, font_scale, 2)
        ty = max(th + 8, y1)
        cv2.rectangle(canvas, (x1, ty - th - 8), (min(cw - 1, x1 + tw + 10), ty), col, -1)
        cv2.putText(canvas, tag, (x1 + 5, ty - 5), cv2.FONT_HERSHEY_SIMPLEX, font_scale, (255, 255, 255), 2, cv2.LINE_AA)

    if stamp_text:
        cv2.rectangle(canvas, (0, 0), (min(cw, 480), 30), (15, 23, 42), -1)
        cv2.putText(canvas, stamp_text, (10, 21), cv2.FONT_HERSHEY_SIMPLEX, 0.56, (248, 250, 252), 1, cv2.LINE_AA)

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    cv2.imwrite(out_path, canvas, [int(cv2.IMWRITE_JPEG_QUALITY), 84])


def handle_scan(req):
    req_id = req.get("reqId")
    cam_id = str(req.get("camId") or "")
    frame_urls = req.get("frameUrls") or []
    enabled_groups = set(req.get("groups") or ["person"])
    conf_thresh = max(0.20, min(0.95, float(req.get("confidence", 0.50))))
    motion_min = max(0.0005, min(0.20, float(req.get("motionMinRatio", 0.004))))
    force = bool(req.get("force", False))
    save_path = str(req.get("savePath") or "")
    stamp = str(req.get("stamp") or "")

    # Optional v3 toggles
    zone_enabled = bool(req.get("zoneEnabled", False))
    zone_points = req.get("zonePoints") if (zone_enabled and isinstance(req.get("zonePoints"), list) and len(req.get("zonePoints")) >= 3) else None
    face_enabled = bool(req.get("faceEnabled", False))
    face_stranger_only = bool(req.get("faceAlertStrangerOnly", False))
    face_thresh = max(0.20, min(0.85, float(req.get("faceThreshold", 0.38))))
    loiter_enabled = bool(req.get("loiteringEnabled", False))
    loiter_sec = max(5, min(600, int(req.get("loiteringSec", 30))))

    img = None
    last_err = ""
    for u in frame_urls:
        try:
            img = fetch_frame(u, timeout=4.0)
            if img is not None:
                break
        except Exception as e:
            last_err = str(e)

    if img is None:
        emit({"reqId": req_id, "ok": False, "error": f"Không lấy được khung hình từ go2rtc ({last_err or 'no frame'})"})
        return

    motion_ratio = 0.0
    motion_mask = None
    # Nếu đang theo dõi lảng vảng (có người vừa xuất hiện gần đây), vẫn cho chạy YOLO kể cả khi người đứng yên!
    now_t = time.time()
    ls = loiter_state_by_cam.get(cam_id)
    active_loiter_watch = bool(loiter_enabled and ls and (now_t - ls.get("last_seen_ts", 0)) < 12.0)

    if not force and not active_loiter_watch:
        has_motion, motion_ratio, motion_mask = check_motion_stage1(cam_id, img, motion_min)
        if not has_motion:
            emit({
                "reqId": req_id,
                "ok": True,
                "skipped": True,
                "motionRatio": round(motion_ratio, 5),
                "detections": [],
                "inferMs": 0.0
            })
            return

    dets, infer_ms = run_yolo(img, enabled_groups, conf_thresh)
    if not force and not active_loiter_watch and motion_mask is not None and dets:
        dets = filter_moving_detections(dets, img.shape, motion_mask)

    # 1. Lọc theo Vùng báo động (Zone ROI)
    if zone_points and dets:
        dets = filter_by_zone(dets, img.shape, zone_points)

    # 2. Nhận diện Khuôn mặt (Người nhà vs Người lạ) — chỉ chạy khi bật & có đối tượng Người
    matched_family = []
    has_stranger = False
    if face_enabled and face_ready and known_faces and dets:
        for d in dets:
            if d["group"] != "person":
                continue
            fm = match_face_in_person_crop(img, d["box"], cos_thresh=face_thresh)
            if fm and fm.get("matched"):
                fname = fm["name"]
                matched_family.append(fname)
                d["faceName"] = fname
                d["faceMatched"] = True
                d["faceScore"] = fm["score"]
                d["label"] = f"Người nhà: {fname}"
                d["draw"] = f"{strip_vi(fname)}"
                d["color"] = (94, 197, 34)  # Xanh lá (BGR)
            else:
                has_stranger = True
                d["faceMatched"] = False
                if fm and fm.get("detected"):
                    d["label"] = "Người lạ"
                    d["draw"] = "Nguoi la"
                    d["color"] = (60, 60, 244)

        # Nếu bật chế độ "Chỉ báo động khi gặp Người lạ" -> loại bỏ các đối tượng Người nhà khỏi báo động
        if face_stranger_only and not force:
            dets = [d for d in dets if not (d["group"] == "person" and d.get("faceMatched"))]

    # 3. Theo dõi Lảng vảng (Loitering)
    loiter_triggered = False
    loiter_duration = 0
    if loiter_enabled:
        has_person = any(d["group"] == "person" for d in dets)
        if has_person:
            if ls and (now_t - ls["last_seen_ts"]) <= 12.0:
                ls["last_seen_ts"] = now_t
            else:
                ls = {"first_ts": now_t, "last_seen_ts": now_t}
                loiter_state_by_cam[cam_id] = ls
            loiter_duration = int(round(now_t - ls["first_ts"]))
            if loiter_duration >= loiter_sec:
                loiter_triggered = True
                for d in dets:
                    if d["group"] == "person" and not d.get("faceMatched"):
                        d["label"] = f"{d['label']} (Lảng vảng {loiter_duration}s)"
                        d["draw"] = f"{d['draw']} {loiter_duration}s"
        else:
            if ls and (now_t - ls["last_seen_ts"]) > 12.0:
                loiter_state_by_cam.pop(cam_id, None)

    saved = False
    if save_path and (len(dets) > 0 or force):
        try:
            annotate_and_save(img, dets, save_path, stamp, zone_points=zone_points)
            saved = True
        except Exception as e:
            last_err = str(e)

    clean_dets = [
        {
            "group": d["group"],
            "label": d["label"],
            "score": d["score"],
            "box": d["box"],
            "faceName": d.get("faceName", ""),
            "faceMatched": bool(d.get("faceMatched", False))
        }
        for d in dets
    ]
    emit({
        "reqId": req_id,
        "ok": True,
        "skipped": False,
        "motionRatio": round(motion_ratio, 5),
        "detections": clean_dets,
        "inferMs": infer_ms,
        "saved": saved,
        "saveErr": "" if saved else last_err,
        "matchedFamily": matched_family,
        "hasStranger": has_stranger,
        "loiterTriggered": loiter_triggered,
        "loiterDuration": loiter_duration
    })


def main():
    try:
        init_model()
        init_face_models()
        emit({
            "ready": True,
            "model": MODEL_PATH,
            "ort": ort.__version__,
            "cv2": cv2.__version__,
            "faceReady": face_ready,
            "faceErr": face_err,
            "faceCount": len(known_faces)
        })
    except Exception as e:
        emit({"ready": False, "error": str(e)})
        sys.exit(1)

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        cmd = req.get("cmd")
        if cmd == "scan":
            try:
                handle_scan(req)
            except Exception as e:
                emit({"reqId": req.get("reqId"), "ok": False, "error": str(e)})
        elif cmd == "extract_face":
            try:
                ok, emb, box, err = extract_face_from_image(str(req.get("imagePath") or ""))
                emit({"reqId": req.get("reqId"), "ok": ok, "embedding": emb, "box": box, "error": err})
            except Exception as e:
                emit({"reqId": req.get("reqId"), "ok": False, "error": str(e)})
        elif cmd == "reload_faces":
            if not face_ready:
                init_face_models()
            cnt = reload_known_faces()
            emit({"reqId": req.get("reqId"), "ok": True, "faceReady": face_ready, "faceCount": cnt, "faceErr": face_err})
        elif cmd == "reset_cam":
            cid = str(req.get("camId") or "")
            prev_gray_by_cam.pop(cid, None)
            loiter_state_by_cam.pop(cid, None)
            emit({"reqId": req.get("reqId"), "ok": True})
        elif cmd == "quit":
            break


if __name__ == "__main__":
    main()
