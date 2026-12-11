#!/usr/bin/env python3
"""TBV Drive Sync v2.0.0 — Home Assistant Add-on & Standalone Server"""
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.parse
import uuid
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SUPERVISOR_TOKEN = os.environ.get("SUPERVISOR_TOKEN", "").strip()
IS_HA_ADDON = bool(SUPERVISOR_TOKEN) or os.path.isdir("/data")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
HTML_FILE = os.path.join(BASE_DIR, "index.html")
DATA_DIR = "/data" if IS_HA_ADDON else os.path.join(BASE_DIR, "data")
os.makedirs(DATA_DIR, exist_ok=True)

OPTIONS = {}
_opt_file = os.path.join(DATA_DIR, "options.json")
if os.path.isfile(_opt_file):
    try:
        with open(_opt_file, "r", encoding="utf-8") as f:
            OPTIONS = json.load(f) or {}
    except Exception:
        OPTIONS = {}

PORT = int(os.environ.get("TBV_SYNC_PORT", "8098"))
RCLONE_CONF = os.path.expanduser(os.environ.get("RCLONE_CONFIG", os.path.join(DATA_DIR, "rclone.conf")))
DESTS_FILE = os.path.join(DATA_DIR, "destinations.json")
TRANSFERS = max(1, min(16, int(OPTIONS.get("transfers") or 4)))
CHECKERS = max(1, min(32, int(OPTIONS.get("checkers") or 8)))
TPSLIMIT = max(1, min(20, int(OPTIONS.get("tpslimit") or 4)))

LOCK = threading.Lock()
JOB = {
    "running": False,
    "mode": "",
    "source_id": "",
    "dest": "",
    "filter": "all",
    "started_at": 0,
    "finished_at": 0,
    "returncode": None,
    "proc": None,
    "logs": deque(maxlen=250),
    "summary": "",
}
QUEUE = deque()
QUEUE_SEQ = 0
HISTORY = deque(maxlen=25)

FILTER_PRESETS = {
    "media_safe": [
        "--include", "*.mp3", "--include", "*.flac", "--include", "*.wav",
        "--include", "*.m4a", "--include", "*.aac", "--include", "*.ogg",
        "--include", "*.opus", "--include", "*.wma", "--include", "*.nrg",
        "--include", "*.ape", "--include", "*.dsf", "--include", "*.dff",
        "--include", "*.cue",
        "--include", "*.mp4", "--include", "*.mkv", "--include", "*.avi",
        "--include", "*.mov", "--include", "*.ts", "--include", "*.webm",
        "--include", "*.srt", "--include", "*.ass", "--include", "*.vtt",
    ],
    "no_exe": [
        "--exclude", "*.exe", "--exclude", "*.bat", "--exclude", "*.cmd",
        "--exclude", "*.scr", "--exclude", "*.vbs", "--exclude", "*.vbe",
        "--exclude", "*.js", "--exclude", "*.jse", "--exclude", "*.msi",
        "--exclude", "*.ps1", "--exclude", "*.lnk", "--exclude", "*.pif",
        "--exclude", "*.com", "--exclude", "*.dll", "--exclude", "*.hta",
    ],
    "music": [
        "--include", "*.mp3", "--include", "*.flac", "--include", "*.wav",
        "--include", "*.m4a", "--include", "*.aac", "--include", "*.ogg",
        "--include", "*.opus", "--include", "*.wma", "--include", "*.nrg",
        "--include", "*.ape", "--include", "*.dsf", "--include", "*.dff",
        "--include", "*.cue",
    ],
    "video": [
        "--include", "*.mp4", "--include", "*.mkv", "--include", "*.avi",
        "--include", "*.mov", "--include", "*.ts", "--include", "*.webm",
        "--include", "*.srt", "--include", "*.ass", "--include", "*.vtt",
    ],
    "all": [],
}


def _default_destinations():
    items = []
    if os.path.isdir("/media"):
        items.append({"id": "ha_media", "kind": "local", "name": "Media HA (/media)", "path": "/media", "builtin": True})
    if os.path.isdir("/share"):
        items.append({"id": "ha_share", "kind": "local", "name": "Share HA (/share)", "path": "/share", "builtin": True})
    if not items:
        fallback = os.environ.get("TBV_NAS_ROOT", "/mnt/Nas")
        items.append({"id": "local_default", "kind": "local", "name": f"Thư mục ({fallback})", "path": fallback, "builtin": True})
    return items


def load_destinations():
    custom = []
    if os.path.isfile(DESTS_FILE):
        try:
            with open(DESTS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    custom = data
        except Exception:
            custom = []
    defaults = _default_destinations()
    seen = {d["id"] for d in defaults}
    out = list(defaults)
    for c in custom:
        if isinstance(c, dict) and c.get("id") and c["id"] not in seen:
            out.append(c)
            seen.add(c["id"])
    return out


def save_custom_destinations(all_dests):
    custom = [d for d in all_dests if not d.get("builtin")]
    with open(DESTS_FILE, "w", encoding="utf-8") as f:
        json.dump(custom, f, ensure_ascii=False, indent=2)


def get_dest_by_id(dest_id):
    dests = load_destinations()
    for d in dests:
        if d["id"] == dest_id:
            return d
    return dests[0] if dests else None


def rclone_obscure(plain_pass):
    if not plain_pass:
        return ""
    out = subprocess.check_output(["rclone", "obscure", str(plain_pass)], timeout=5)
    return out.decode("utf-8", errors="ignore").strip()


def smb_rclone_target(dest, rel="", sub=""):
    host = str(dest.get("host") or "").strip()
    share = str(dest.get("share") or "").strip().strip("/\\")
    base_sub = str(dest.get("subfolder") or "").strip().strip("/\\")
    user = str(dest.get("user") or "").strip()
    obs_pass = str(dest.get("pass_obscured") or "").strip()
    parts = [p for p in [share, base_sub, str(rel or "").strip("/\\"), str(sub or "").strip("/\\")] if p]
    remote_path = "/".join(parts)
    opts = [f"host={host}"]
    if user:
        opts.append(f"user={user}")
    if obs_pass:
        opts.append(f"pass={obs_pass}")
    return f":smb,{','.join(opts)}:{remote_path}"


def safe_local_path(root, rel):
    real_root = os.path.realpath(root)
    clean = str(rel or "").replace("\\", "/").strip("/")
    segs = [s for s in clean.split("/") if s and s not in (".", "..")]
    full = os.path.realpath(os.path.join(real_root, *segs)) if segs else real_root
    if full != real_root and not full.startswith(real_root + os.sep):
        raise ValueError("Đường dẫn nằm ngoài thư mục cho phép")
    return full, "/".join(segs)


def parse_gdrive_link(raw):
    s = str(raw or "").strip()
    m = re.search(r"file/d/([a-zA-Z0-9_-]+)", s)
    if m:
        return ("file", m.group(1))
    m = re.search(r"folders/([a-zA-Z0-9_-]+)", s)
    if m:
        return ("folder", m.group(1))
    m = re.search(r"[?&]id=([a-zA-Z0-9_-]+)", s)
    if m:
        return ("folder", m.group(1))
    return ("folder", re.sub(r"[^a-zA-Z0-9_-]", "", s))


def has_rclone_remote():
    if not os.path.isfile(RCLONE_CONF):
        return False
    try:
        with open(RCLONE_CONF, "r", encoding="utf-8", errors="ignore") as f:
            return "[gdrive]" in f.read()
    except Exception:
        return False


def get_storage_info(dest_id=""):
    dest = get_dest_by_id(dest_id)
    local_info = {"ok": False, "label": "Kho lưu trữ"}
    if dest:
        local_info["label"] = dest.get("name") or dest.get("id")
        if dest.get("kind") == "local":
            p = dest.get("path", "")
            try:
                if os.path.isdir(p):
                    du = shutil.disk_usage(p)
                    local_info.update({"ok": True, "root": p, "total": du.total, "used": du.used, "free": du.free})
            except Exception as e:
                local_info["error"] = str(e)
        elif dest.get("kind") == "smb":
            try:
                target = smb_rclone_target(dest)
                out = subprocess.check_output(
                    ["rclone", "about", target, "--json"],
                    stderr=subprocess.STDOUT, timeout=12
                )
                d = json.loads(out.decode("utf-8", errors="ignore") or "{}")
                local_info.update({
                    "ok": True, "root": f"\\\\{dest['host']}\\{dest['share']}",
                    "total": d.get("total", 0), "used": d.get("used", 0), "free": d.get("free", 0)
                })
            except Exception:
                local_info.update({"ok": True, "root": f"\\\\{dest['host']}\\{dest['share']}", "total": 0, "used": 0, "free": 0, "smb_no_about": True})

    gd_info = {"ok": False, "configured": has_rclone_remote()}
    if gd_info["configured"]:
        try:
            out = subprocess.check_output(
                ["rclone", "--config", RCLONE_CONF, "about", "gdrive:", "--json"],
                stderr=subprocess.STDOUT, timeout=20
            )
            data = json.loads(out.decode("utf-8", errors="ignore") or "{}")
            gd_info.update({
                "ok": True,
                "total": data.get("total", 0),
                "used": data.get("used", 0),
                "free": data.get("free", 0),
            })
        except Exception as e:
            gd_info["error"] = str(e)
    return {"nas": local_info, "gdrive": gd_info}


def build_job_spec(raw_link, mode, flt, gdrive_dest, dest_id, nas_path, nas_sub):
    kind, fid = parse_gdrive_link(raw_link)
    if not fid:
        raise ValueError("Link Google Drive không hợp lệ!")
    if flt not in FILTER_PRESETS:
        flt = "all"

    if mode == "gdrive":
        folder = str(gdrive_dest or "Kho_Copy_Moi").strip().strip("/\\") or "Kho_Copy_Moi"
        dest_arg = f"gdrive:{folder}"
        dest_label = f"Google Drive / {folder}"
    elif mode == "nas":
        dest = get_dest_by_id(dest_id)
        if not dest:
            raise ValueError("Chưa chọn kho lưu trữ đích!")
        sub_name = str(nas_sub or "").strip().strip("/\\")
        if dest.get("kind") == "local":
            base_p, norm_rel = safe_local_path(dest["path"], nas_path)
            dest_arg = os.path.join(base_p, sub_name) if sub_name else base_p
            dest_arg = os.path.realpath(dest_arg)
            real_root = os.path.realpath(dest["path"])
            if dest_arg != real_root and not dest_arg.startswith(real_root + os.sep):
                raise ValueError("Đường dẫn đích nằm ngoài thư mục gốc")
            os.makedirs(dest_arg, exist_ok=True)
            rel_show = "/".join([p for p in [norm_rel, sub_name] if p])
            dest_label = f"{dest['name']}" + (f" / {rel_show}" if rel_show else "")
        elif dest.get("kind") == "smb":
            dest_arg = smb_rclone_target(dest, nas_path, sub_name)
            rel_show = "/".join([p for p in [str(nas_path or "").strip("/\\"), sub_name] if p])
            dest_label = f"SMB {dest['name']}" + (f" / {rel_show}" if rel_show else "")
        else:
            raise ValueError("Loại kho đích không hợp lệ")
    else:
        raise ValueError("Chế độ không hợp lệ")

    if kind == "file":
        dest_with_slash = dest_arg.rstrip("/") + "/"
        cmd = [
            "rclone", "--config", RCLONE_CONF, "backend", "copyid",
            "gdrive:", fid, dest_with_slash,
            "--drive-server-side-across-configs", "--stats=3s", "--stats-one-line", "-v"
        ]
    else:
        src = f"gdrive,root_folder_id={fid}:"
        cmd = ["rclone", "--config", RCLONE_CONF, "copy", src, dest_arg]
        if mode == "gdrive":
            cmd += ["--drive-server-side-across-configs", "--drive-stop-on-upload-limit"]
        if FILTER_PRESETS[flt]:
            cmd += ["--ignore-case"] + FILTER_PRESETS[flt]
        cmd += [f"--transfers={TRANSFERS}", f"--checkers={CHECKERS}", f"--tpslimit={TPSLIMIT}", "--stats=3s", "--stats-one-line", "-v"]

    return {
        "cmd": cmd,
        "mode": mode,
        "kind": kind,
        "source_id": fid,
        "dest": dest_label,
        "filter": flt,
        "added_at": time.time(),
    }


def start_next_locked():
    if JOB["running"] or not QUEUE:
        return False
    spec = QUEUE.popleft()
    JOB["running"] = True
    JOB["mode"] = spec["mode"]
    JOB["source_id"] = spec["source_id"]
    JOB["dest"] = spec["dest"]
    JOB["filter"] = spec["filter"]
    JOB["started_at"] = time.time()
    JOB["finished_at"] = 0
    JOB["returncode"] = None
    JOB["summary"] = "Đang khởi động rclone..."
    t = threading.Thread(target=run_job_thread, args=(spec,), daemon=True)
    t.start()
    return True


def run_job_thread(spec):
    cmd = spec["cmd"]
    mode = spec["mode"]
    source_id = spec["source_id"]
    dest = spec["dest"]
    flt = spec["filter"]

    with LOCK:
        JOB["logs"].append(f"[{time.strftime('%H:%M:%S')}] ▶ Bắt đầu: {mode} ({source_id[:12]}...) -> {dest}")

    rc = -1
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="ignore", bufsize=1
        )
        with LOCK:
            JOB["proc"] = proc

        for line in proc.stdout:
            s = line.strip()
            if not s:
                continue
            with LOCK:
                if any(k in s for k in ("Transferred:", "Server Side Copies:", "Checks:", "Elapsed time:", "MiB /", "GiB /", "KiB /", "ETA ")):
                    JOB["summary"] = s
                JOB["logs"].append(s)
        rc = proc.wait()
    except Exception as e:
        with LOCK:
            JOB["logs"].append(f"[LỖI] {e}")
    finally:
        with LOCK:
            JOB["running"] = False
            JOB["finished_at"] = time.time()
            JOB["returncode"] = rc
            JOB["proc"] = None
            status_txt = "Hoàn tất" if rc == 0 else f"Đã dừng (mã {rc})"
            JOB["logs"].append(f"[{time.strftime('%H:%M:%S')}] === {status_txt} ({dest}) ===")
            HISTORY.appendleft({
                "mode": mode,
                "source_id": source_id,
                "dest": dest,
                "filter": flt,
                "started_at": JOB["started_at"],
                "finished_at": JOB["finished_at"],
                "returncode": rc,
            })
            if QUEUE:
                JOB["logs"].append(f"[{time.strftime('%H:%M:%S')}] ⏭ Chuyển tiếp sang link kế trong hàng đợi (còn {len(QUEUE)})...")
                start_next_locked()


def normalize_rclone_input(raw_text):
    txt = str(raw_text or "").strip()
    if not txt:
        raise ValueError("Chưa nhập nội dung cấu hình hoặc Token Google Drive!")
    # Case 1: User pasted raw JSON token from `rclone authorize "drive"`
    if txt.startswith("{") and "access_token" in txt:
        parsed = json.loads(txt)
        token_compact = json.dumps(parsed, separators=(",", ":"))
        return f"[gdrive]\ntype = drive\nscope = drive\ntoken = {token_compact}\n"
    # Case 2: User pasted full rclone.conf — ensure a [gdrive] section exists
    if "[gdrive]" in txt:
        return txt + "\n"
    m = re.search(r"^\s*\[([^\]]+)\]", txt, flags=re.M)
    if m and "type = drive" in txt:
        txt = re.sub(r"^\s*\[" + re.escape(m.group(1)) + r"\]", "[gdrive]", txt, count=1, flags=re.M)
        return txt + "\n"
    raise ValueError('Nội dung không hợp lệ! Hãy dán Token JSON từ lệnh `rclone authorize "drive"` hoặc nội dung file `rclone.conf` có mục [gdrive].')


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        n = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(n).decode("utf-8", errors="ignore") if n > 0 else "{}"
        return json.loads(raw or "{}")

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/" or path == "/index.html":
            with open(HTML_FILE, "rb") as f:
                data = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        if path == "/api/destinations":
            dests = []
            for d in load_destinations():
                item = {k: v for k, v in d.items() if k != "pass_obscured"}
                dests.append(item)
            return self._send_json({"success": True, "destinations": dests, "is_ha_addon": IS_HA_ADDON})

        if path == "/api/storage":
            dest_id = (qs.get("dest_id") or [""])[0]
            return self._send_json({"success": True, **get_storage_info(dest_id)})

        if path == "/api/status":
            with LOCK:
                q_view = [{
                    "qid": x.get("qid"),
                    "mode": x["mode"],
                    "kind": x.get("kind", "folder"),
                    "source_id": x["source_id"],
                    "dest": x["dest"],
                    "filter": x["filter"],
                    "added_at": x.get("added_at", 0),
                } for x in QUEUE]
                payload = {
                    "success": True,
                    "configured": has_rclone_remote(),
                    "is_ha_addon": IS_HA_ADDON,
                    "running": JOB["running"],
                    "mode": JOB["mode"],
                    "source_id": JOB["source_id"],
                    "dest": JOB["dest"],
                    "filter": JOB["filter"],
                    "started_at": JOB["started_at"],
                    "finished_at": JOB["finished_at"],
                    "returncode": JOB["returncode"],
                    "summary": JOB["summary"],
                    "logs": list(JOB["logs"]),
                    "queue": q_view,
                    "history": list(HISTORY),
                }
            return self._send_json(payload)

        if path == "/api/nas/dirs":
            dest_id = (qs.get("dest_id") or [""])[0]
            rel = (qs.get("path") or [""])[0]
            dest = get_dest_by_id(dest_id)
            if not dest:
                return self._send_json({"success": False, "message": "Không tìm thấy kho đích"}, 404)
            try:
                if dest.get("kind") == "local":
                    full, norm = safe_local_path(dest["path"], rel)
                    dirs = []
                    if os.path.isdir(full):
                        for name in sorted(os.listdir(full), key=lambda x: x.lower()):
                            if not name.startswith(".") and os.path.isdir(os.path.join(full, name)):
                                dirs.append(name)
                    return self._send_json({"success": True, "dest_id": dest["id"], "root_label": dest["name"], "path": norm, "dirs": dirs})
                elif dest.get("kind") == "smb":
                    norm = str(rel or "").replace("\\", "/").strip("/")
                    target = smb_rclone_target(dest, norm)
                    out = subprocess.check_output(
                        ["rclone", "lsf", "--dirs-only", target],
                        stderr=subprocess.STDOUT, timeout=15
                    ).decode("utf-8", errors="ignore")
                    dirs = sorted([ln.strip().rstrip("/") for ln in out.splitlines() if ln.strip()], key=lambda x: x.lower())
                    return self._send_json({"success": True, "dest_id": dest["id"], "root_label": dest["name"], "path": norm, "dirs": dirs})
            except Exception as e:
                return self._send_json({"success": False, "message": str(e)}, 400)

        self._send_json({"success": False, "message": "Not found"}, 404)

    def do_POST(self):
        global QUEUE_SEQ
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/")
        try:
            body = self._read_json()
        except Exception:
            return self._send_json({"success": False, "message": "JSON không hợp lệ"}, 400)

        if path == "/api/rclone-config":
            try:
                conf_txt = normalize_rclone_input(body.get("content", ""))
                os.makedirs(os.path.dirname(RCLONE_CONF), exist_ok=True)
                with open(RCLONE_CONF, "w", encoding="utf-8") as f:
                    f.write(conf_txt)
                os.chmod(RCLONE_CONF, 0o600)
                # Quick verify with rclone about
                out = subprocess.check_output(
                    ["rclone", "--config", RCLONE_CONF, "about", "gdrive:", "--json"],
                    stderr=subprocess.STDOUT, timeout=20
                )
                d = json.loads(out.decode("utf-8", errors="ignore") or "{}")
                return self._send_json({"success": True, "message": "Đã kết nối Google Drive thành công!", "gdrive": d})
            except subprocess.CalledProcessError as e:
                msg = (e.output or b"").decode("utf-8", errors="ignore")[-260:]
                return self._send_json({"success": False, "message": f"Đã lưu nhưng kiểm tra kết nối thất bại: {msg}"}, 400)
            except Exception as e:
                return self._send_json({"success": False, "message": str(e)}, 400)

        if path == "/api/rclone-disconnect":
            try:
                if os.path.isfile(RCLONE_CONF):
                    os.remove(RCLONE_CONF)
                return self._send_json({"success": True, "message": "Đã ngắt kết nối Google Drive!"})
            except Exception as e:
                return self._send_json({"success": False, "message": str(e)}, 400)

        if path == "/api/destinations/add":
            kind = str(body.get("kind") or "smb").strip().lower()
            name = str(body.get("name") or "").strip()
            if not name:
                return self._send_json({"success": False, "message": "Vui lòng nhập tên hiển thị cho kho lưu trữ!"}, 400)
            all_dests = load_destinations()
            if kind == "local":
                p = str(body.get("path") or "").strip()
                if not p or not os.path.isdir(p):
                    return self._send_json({"success": False, "message": f"Thư mục không tồn tại trên hệ thống: {p}"}, 400)
                new_d = {"id": "local_" + uuid.uuid4().hex[:6], "kind": "local", "name": name, "path": os.path.realpath(p), "builtin": False}
            elif kind == "smb":
                host = str(body.get("host") or "").strip()
                share = str(body.get("share") or "").strip().strip("/\\")
                subfolder = str(body.get("subfolder") or "").strip().strip("/\\")
                user = str(body.get("user") or "").strip()
                raw_pass = str(body.get("pass") or "")
                if not host or not share:
                    return self._send_json({"success": False, "message": "Vui lòng nhập đầy đủ IP NAS và Tên Share!"}, 400)
                try:
                    obs = rclone_obscure(raw_pass) if raw_pass else ""
                    cand = {
                        "id": "smb_" + uuid.uuid4().hex[:6], "kind": "smb", "name": name,
                        "host": host, "share": share, "subfolder": subfolder,
                        "user": user, "pass_obscured": obs, "builtin": False,
                    }
                    # Verify SMB connectivity via rclone lsf
                    target = smb_rclone_target(cand)
                    subprocess.check_output(["rclone", "lsf", "--max-depth", "1", target], stderr=subprocess.STDOUT, timeout=15)
                    new_d = cand
                except subprocess.CalledProcessError as e:
                    msg = (e.output or b"").decode("utf-8", errors="ignore")[-240:]
                    return self._send_json({"success": False, "message": f"Không kết nối được NAS SMB: {msg}"}, 400)
                except Exception as e:
                    return self._send_json({"success": False, "message": str(e)}, 400)
            else:
                return self._send_json({"success": False, "message": "Loại kho không hợp lệ"}, 400)

            all_dests.append(new_d)
            save_custom_destinations(all_dests)
            safe_list = [{k: v for k, v in d.items() if k != "pass_obscured"} for d in all_dests]
            return self._send_json({"success": True, "message": f"Đã thêm kho '{name}' thành công!", "destinations": safe_list, "added_id": new_d["id"]})

        if path == "/api/destinations/delete":
            did = str(body.get("id") or "").strip()
            all_dests = load_destinations()
            kept = [d for d in all_dests if d["id"] != did or d.get("builtin")]
            save_custom_destinations(kept)
            safe_list = [{k: v for k, v in d.items() if k != "pass_obscured"} for d in kept]
            return self._send_json({"success": True, "message": "Đã xóa kho lưu trữ", "destinations": safe_list})

        if path == "/api/nas/mkdir":
            dest = get_dest_by_id(body.get("dest_id", ""))
            parent = body.get("parent", "")
            name = re.sub(r'[\/:*?"<>|]+', "", str(body.get("name", "")).strip())
            if not dest or not name:
                return self._send_json({"success": False, "message": "Tên thư mục không hợp lệ"}, 400)
            try:
                if dest.get("kind") == "local":
                    base_p, norm = safe_local_path(dest["path"], parent)
                    target = os.path.realpath(os.path.join(base_p, name))
                    real_root = os.path.realpath(dest["path"])
                    if not target.startswith(real_root + os.sep):
                        raise ValueError("Đường dẫn không hợp lệ")
                    os.makedirs(target, exist_ok=True)
                    new_rel = (norm + "/" + name).strip("/")
                    return self._send_json({"success": True, "path": new_rel})
                elif dest.get("kind") == "smb":
                    target = smb_rclone_target(dest, parent, name)
                    subprocess.check_output(["rclone", "mkdir", target], stderr=subprocess.STDOUT, timeout=15)
                    new_rel = (str(parent or "").strip("/") + "/" + name).strip("/")
                    return self._send_json({"success": True, "path": new_rel})
            except Exception as e:
                return self._send_json({"success": False, "message": str(e)}, 400)

        if path == "/api/inspect":
            if not has_rclone_remote():
                return self._send_json({"success": False, "message": "Chưa gắn Google Drive! Hãy bấm '⚙️ Cài đặt Drive & NAS' để kết nối trước."}, 400)
            raw_link = str(body.get("link", "")).strip()
            first_line = next((ln.strip() for ln in raw_link.splitlines() if ln.strip()), "")
            kind, fid = parse_gdrive_link(first_line)
            if not fid:
                return self._send_json({"success": False, "message": "Link hoặc ID Google Drive không hợp lệ"}, 400)
            if kind == "file":
                return self._send_json({"success": True, "id": fid, "kind": "file", "items": [{"Name": f"File đơn lẻ (ID: {fid})", "IsDir": False, "Size": 0}]})
            try:
                src = f"gdrive,root_folder_id={fid}:"
                out = subprocess.check_output(
                    ["rclone", "--config", RCLONE_CONF, "lsjson", src, "--max-depth", "1"],
                    stderr=subprocess.STDOUT, timeout=30
                )
                items = json.loads(out.decode("utf-8", errors="ignore") or "[]")
                items.sort(key=lambda x: (not x.get("IsDir", False), x.get("Name", "").lower()))
                return self._send_json({"success": True, "id": fid, "kind": "folder", "items": items[:120]})
            except subprocess.CalledProcessError as e:
                msg = (e.output or b"").decode("utf-8", errors="ignore")[-400:]
                return self._send_json({"success": False, "message": msg or "Không đọc được thư mục Drive"}, 400)
            except Exception as e:
                return self._send_json({"success": False, "message": str(e)}, 400)

        if path == "/api/start":
            if not has_rclone_remote():
                return self._send_json({"success": False, "message": "Chưa gắn Google Drive! Hãy bấm '⚙️ Cài đặt Drive & NAS' để kết nối trước."}, 400)
            mode = body.get("mode", "nas")
            flt = body.get("filter", "media_safe")
            gdrive_dest = body.get("gdrive_dest", "")
            dest_id = body.get("dest_id", "")
            nas_path = body.get("nas_path", "")
            nas_sub = body.get("nas_sub", "")

            raw_links = body.get("links")
            if isinstance(raw_links, list):
                link_list = [str(x).strip() for x in raw_links if str(x).strip()]
            else:
                raw_single = str(body.get("link", ""))
                link_list = [ln.strip() for ln in re.split(r"[\r\n]+", raw_single) if ln.strip()]

            if not link_list:
                return self._send_json({"success": False, "message": "Chưa nhập link Google Drive!"}, 400)

            specs = []
            try:
                for ln in link_list:
                    specs.append(build_job_spec(ln, mode, flt, gdrive_dest, dest_id, nas_path, nas_sub))
            except Exception as e:
                return self._send_json({"success": False, "message": str(e)}, 400)

            with LOCK:
                was_running = JOB["running"]
                for sp in specs:
                    QUEUE_SEQ += 1
                    sp["qid"] = QUEUE_SEQ
                    QUEUE.append(sp)
                if not was_running:
                    JOB["logs"].clear()
                    start_next_locked()
                    msg = f"Đã bắt đầu tải ngay ({len(specs)} link)" if len(specs) > 1 else "Đã bắt đầu chạy ngầm 24/7!"
                else:
                    JOB["logs"].append(f"[{time.strftime('%H:%M:%S')}] ➕ Đã thêm {len(specs)} link vào hàng đợi (tổng chờ: {len(QUEUE)})")
                    msg = f"Đã thêm {len(specs)} link vào hàng đợi (đang chờ {len(QUEUE)} link)!"
                q_len = len(QUEUE)
            return self._send_json({"success": True, "queued": was_running, "added": len(specs), "queue_len": q_len, "message": msg})

        if path == "/api/queue/remove":
            qid = body.get("qid")
            with LOCK:
                before = len(QUEUE)
                kept = deque(x for x in QUEUE if x.get("qid") != qid)
                QUEUE.clear()
                QUEUE.extend(kept)
                removed = before - len(QUEUE)
            return self._send_json({"success": True, "removed": removed, "queue_len": len(QUEUE)})

        if path == "/api/queue/clear":
            with LOCK:
                QUEUE.clear()
                JOB["logs"].append(f"[{time.strftime('%H:%M:%S')}] 🗑️ Đã xóa toàn bộ hàng đợi chờ tải.")
            return self._send_json({"success": True, "queue_len": 0})

        if path == "/api/stop":
            clear_q = bool(body.get("clear_queue", False))
            with LOCK:
                if clear_q:
                    QUEUE.clear()
                p = JOB.get("proc")
                if p and JOB["running"]:
                    try:
                        p.terminate()
                        JOB["logs"].append(f"[{time.strftime('%H:%M:%S')}] ⏹ Đã gửi lệnh dừng tác vụ hiện tại...")
                    except Exception:
                        pass
            return self._send_json({"success": True})

        self._send_json({"success": False, "message": "Not found"}, 404)


if __name__ == "__main__":
    print(f"[TBV Drive Sync v2.0.0] Mode={'HA_ADDON' if IS_HA_ADDON else 'STANDALONE'} Port={PORT} Data={DATA_DIR}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
