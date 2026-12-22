#!/usr/bin/env python3
"""TBV Drive Sync v2.2.3 — Google Drive, Cloud & Telegram Music Sync (HA Add-on & Standalone)"""
import html as _html
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SUPERVISOR_TOKEN = os.environ.get("SUPERVISOR_TOKEN", "").strip()
IS_HA_ADDON = bool(SUPERVISOR_TOKEN) or os.path.isfile("/data/options.json")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
HTML_FILE = os.path.join(BASE_DIR, "tbv_drive_sync.html")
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
    if IS_HA_ADDON:
        if os.path.isdir("/media"):
            items.append({"id": "ha_media", "kind": "local", "name": "Media HA (/media)", "path": "/media", "builtin": True})
        if os.path.isdir("/share"):
            items.append({"id": "ha_share", "kind": "local", "name": "Share HA (/share)", "path": "/share", "builtin": True})
    if not items:
        fallback = os.environ.get("TBV_NAS_ROOT", "/mnt/Nas")
        if not os.path.isdir(fallback) and os.path.isdir("/media"):
            fallback = "/media"
        items.append({"id": "local_default", "kind": "local", "name": f"Kho NAS ({fallback})", "path": fallback, "builtin": True})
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
    _write_text_atomic_600(DESTS_FILE, json.dumps(custom, ensure_ascii=False, indent=2))


def get_dest_by_id(dest_id):
    dests = load_destinations()
    for d in dests:
        if d["id"] == dest_id:
            return d
    return dests[0] if dests else None


def rclone_obscure(plain_pass):
    if not plain_pass:
        return ""
    out = subprocess.check_output(["rclone", "obscure", "--", str(plain_pass)], timeout=5)
    return out.decode("utf-8", errors="ignore").strip()


def smb_rclone_target(dest, rel="", sub=""):
    host = str(dest.get("host") or "").strip()
    share = str(dest.get("share") or "").strip().strip("/\\")
    base_sub = str(dest.get("subfolder") or "").strip().strip("/\\")
    user = str(dest.get("user") or "").strip()
    obs_pass = str(dest.get("pass_obscured") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]+", host) or any(c in user for c in (",", ":", "\r", "\n")):
        raise ValueError("Host hoặc User SMB chứa ký tự không hợp lệ!")
    def _clean_smb_segs(val):
        return [x for x in str(val or "").replace("\\", "/").split("/") if x and x not in (".", "..")]
    parts = _clean_smb_segs(share) + _clean_smb_segs(base_sub) + _clean_smb_segs(rel) + _clean_smb_segs(sub)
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



def list_rclone_remotes():
    if not os.path.isfile(RCLONE_CONF):
        return []
    try:
        txt = open(RCLONE_CONF, "r", encoding="utf-8", errors="ignore").read()
        return re.findall(r"^\s*\[([a-zA-Z0-9_-]+)\]\s*$", txt, flags=re.M)
    except Exception:
        return []


def _write_text_atomic_600(path, content):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def upsert_rclone_section(name, body_lines):
    os.makedirs(os.path.dirname(RCLONE_CONF) or ".", exist_ok=True)
    existing = ""
    if os.path.isfile(RCLONE_CONF):
        existing = open(RCLONE_CONF, "r", encoding="utf-8", errors="ignore").read()
    cleaned = re.sub(r"(?ms)^\s*\[" + re.escape(name) + r"\].*?(?=^\s*\[|\Z)", "", existing).strip()
    new_sec = f"[{name}]\n" + "\n".join(body_lines) + "\n"
    final_txt = (cleaned + "\n\n" + new_sec) if cleaned else new_sec
    _write_text_atomic_600(RCLONE_CONF, final_txt)


def _assert_public_url(u_str):
    u = urllib.parse.urlparse(u_str)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ValueError("URL không hợp lệ!")
    for info in socket.getaddrinfo(u.hostname, None):
        ip = ipaddress.ip_address(info[4][0])
        if getattr(ip, "ipv4_mapped", None):
            ip = ip.ipv4_mapped
        if (not ip.is_global or ip.is_private or ip.is_loopback or
                ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified):
            raise ValueError("Không cho phép tải từ địa chỉ nội bộ!")


class _NoPrivateRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        _assert_public_url(target)
        return super().redirect_request(req, fp, code, msg, headers, target)


def _resolve_safe_redirects(url, max_hops=5):
    cur = url
    class _Stop(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a):
            return None
    opener = urllib.request.build_opener(_Stop())
    for _ in range(max_hops):
        _assert_public_url(cur)
        req = urllib.request.Request(cur, method="GET", headers={"User-Agent": "Mozilla/5.0", "Range": "bytes=0-0"})
        try:
            with opener.open(req, timeout=10) as r:
                final_u = r.geturl()
                _assert_public_url(final_u)
                return final_u
        except urllib.error.HTTPError as e:
            if e.code in (301, 302, 303, 307, 308) and e.headers.get("Location"):
                cur = urllib.parse.urljoin(cur, e.headers["Location"])
                continue
            _assert_public_url(cur)
            return cur
    raise ValueError("Quá nhiều lượt chuyển hướng URL!")


def resolve_mediafire_url(url):
    _assert_public_url(url)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    opener = urllib.request.build_opener(_NoPrivateRedirect())
    with opener.open(req, timeout=12) as resp:
        page = resp.read(350000).decode("utf-8", errors="ignore")
    m = re.search(r'href="(https?://download\d*\.mediafire\.com/[^"]+)"', page)
    if not m:
        m = re.search(r'id="downloadButton"[^>]*href="([^"]+)"', page)
    if m:
        return _html.unescape(m.group(1))
    raise ValueError("Không lấy được link tải trực tiếp từ MediaFire (link có thể là thư mục hoặc đã hỏng).")


def parse_any_source(raw):
    s = str(raw or "").strip()
    if not s:
        return ("invalid", "")
    if "drive.google.com" in s or "docs.google.com" in s:
        k, fid = parse_gdrive_link(s)
        return (f"gdrive_{k}", fid)
    if re.match(r"^https?://(?:www\.)?mediafire\.com/", s, flags=re.I):
        return ("mediafire", s)
    if re.match(r"^https?://", s, flags=re.I):
        return ("http_url", s)
    m_rem = re.match(r"^([a-zA-Z0-9_-]+):(.*)$", s)
    if m_rem:
        rname = m_rem.group(1)
        if rname in list_rclone_remotes():
            return ("rclone_remote", s)
        raise ValueError(f"Chưa cấu hình Cloud [{rname}]! Hãy vào '⚙️ Cài đặt Drive & NAS' để gắn tài khoản {rname} trước.")
    fid = re.sub(r"[^a-zA-Z0-9_-]", "", s)
    if len(fid) >= 15:
        return ("gdrive_folder", fid)
    return ("invalid", "")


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



FOLDER_NAME_CACHE = {}


def sanitize_folder_name(name):
    s = re.sub(r'[\/:*?"<>|\x00-\x1f]+', " ", str(name or "")).strip()
    s = re.sub(r"\s+", " ", s).strip(" .")
    return s[:180]


def _read_gdrive_access_token():
    if not os.path.isfile(RCLONE_CONF):
        return ""
    try:
        txt = open(RCLONE_CONF, "r", encoding="utf-8", errors="ignore").read()
        m = re.search(r"\[gdrive\](.*?)(?:\n\[|\Z)", txt, flags=re.S)
        sec = m.group(1) if m else txt
        tm = re.search(r"^\s*token\s*=\s*(\{.+\})\s*$", sec, flags=re.M)
        if not tm:
            return ""
        tok = json.loads(tm.group(1))
        return str(tok.get("access_token") or "")
    except Exception:
        return ""


def fetch_gdrive_folder_name(fid):
    if not fid:
        return ""
    if fid in FOLDER_NAME_CACHE:
        return FOLDER_NAME_CACHE[fid]

    # 1. Try Google Drive API v3 using rclone's OAuth token (works for both private & shared folders)
    api_url = f"https://www.googleapis.com/drive/v3/files/{urllib.parse.quote(fid)}?fields=name,mimeType&supportsAllDrives=true"
    for attempt in range(2):
        token = _read_gdrive_access_token()
        if not token:
            break
        try:
            req = urllib.request.Request(api_url, headers={"Authorization": f"Bearer {token}"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore") or "{}")
                name = sanitize_folder_name(data.get("name", ""))
                if name:
                    FOLDER_NAME_CACHE[fid] = name
                    return name
            break
        except urllib.error.HTTPError as e:
            if e.code == 401 and attempt == 0:
                # Refresh OAuth token via rclone and retry once
                try:
                    subprocess.run(["rclone", "--config", RCLONE_CONF, "about", "gdrive:", "--json"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
                except Exception:
                    break
                continue
            break
        except Exception:
            break

    # 2. Fallback: public folder HTML <title>
    try:
        req = urllib.request.Request(
            f"https://drive.google.com/drive/folders/{urllib.parse.quote(fid)}",
            headers={"User-Agent": "Mozilla/5.0"}
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            page = resp.read(200000).decode("utf-8", errors="ignore")
        m = re.search(r"<title>(.*?)</title>", page, flags=re.S | re.I)
        if m:
            raw_t = _html.unescape(m.group(1)).strip()
            raw_t = re.sub(r"\s*-\s*Google Drive\s*$", "", raw_t, flags=re.I)
            name = sanitize_folder_name(raw_t)
            if name and name.lower() not in ("google drive", "meet google drive"):
                FOLDER_NAME_CACHE[fid] = name
                return name
    except Exception:
        pass
    return ""


def build_job_spec(raw_link, mode, flt, gdrive_dest, dest_id, nas_path, nas_sub, keep_root_folder=True, multi_link=False):
    src_type, fid = parse_any_source(raw_link)
    if src_type == "invalid" or not fid:
        raise ValueError("Link nguồn không hợp lệ! Hỗ trợ: Google Drive, MediaFire, Link tải trực tiếp (HTTP/HTTPS), hoặc remote rclone (onedrive:, mega:, dropbox:).")
    if src_type.startswith("gdrive_") and not has_rclone_remote():
        raise ValueError("Chưa gắn Google Drive! Hãy bấm '⚙️ Cài đặt Drive & NAS' để kết nối trước.")
    if flt not in FILTER_PRESETS:
        flt = "all"

    kind = "file" if src_type in ("gdrive_file", "mediafire", "http_url") else "folder"
    root_folder_name = ""
    if src_type == "gdrive_folder" and keep_root_folder:
        root_folder_name = fetch_gdrive_folder_name(fid)
    elif src_type == "rclone_remote" and keep_root_folder:
        tail = fid.split(":", 1)[1].strip("/\\")
        if tail:
            root_folder_name = sanitize_folder_name(tail.split("/")[-1])

    if mode == "gdrive":
        folder = str(gdrive_dest or "Kho_Copy_Moi").strip().strip("/\\") or "Kho_Copy_Moi"
        if root_folder_name:
            folder = f"{folder}/{root_folder_name}"
        dest_arg = f"gdrive:{folder}"
        dest_label = f"Google Drive / {folder}"
    elif mode == "nas":
        dest = get_dest_by_id(dest_id)
        if not dest:
            raise ValueError("Chưa chọn kho lưu trữ đích!")
        user_sub = str(nas_sub or "").strip().strip("/\\")
        if root_folder_name:
            if not user_sub:
                sub_name = root_folder_name
            elif multi_link:
                sub_name = f"{user_sub}/{root_folder_name}"
            else:
                sub_name = user_sub
        else:
            sub_name = user_sub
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

    if src_type == "gdrive_file":
        dest_with_slash = dest_arg.rstrip("/") + "/"
        cmd = [
            "rclone", "--config", RCLONE_CONF, "backend", "copyid",
            "gdrive:", fid, dest_with_slash,
            "--drive-server-side-across-configs", "--stats=3s", "--stats-one-line", "-v"
        ]
    elif src_type in ("mediafire", "http_url"):
        if src_type == "mediafire":
            _assert_public_url(fid)
            dl_url = resolve_mediafire_url(fid)
        else:
            dl_url = fid
        dl_url = _resolve_safe_redirects(dl_url)
        cmd = [
            "rclone", "--config", RCLONE_CONF, "copyurl", dl_url, dest_arg,
            "--auto-filename", "--stats=3s", "--stats-one-line", "-v"
        ]
    elif src_type == "rclone_remote":
        cmd = ["rclone", "--config", RCLONE_CONF, "copy", fid, dest_arg]
        if FILTER_PRESETS[flt]:
            cmd += ["--ignore-case"] + FILTER_PRESETS[flt]
        cmd += [f"--transfers={TRANSFERS}", f"--checkers={CHECKERS}", "--stats=3s", "--stats-one-line", "-v"]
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
    # Case 2: User pasted full rclone.conf — only allow safe cloud remote types
    allowed_types = {"drive", "mega", "onedrive", "dropbox"}
    allowed_keys = {
        "type", "scope", "token", "client_id", "client_secret",
        "root_folder_id", "team_drive", "user", "pass", "drive_id", "drive_type"
    }
    for raw_ln in txt.splitlines():
        ln = raw_ln.strip()
        if not ln or ln.startswith(("#", ";", "[")):
            continue
        m_kv = re.match(r"^([a-zA-Z0-9_-]+)\s*[:=]\s*(.*)$", ln)
        if not m_kv or m_kv.group(1).lower() not in allowed_keys:
            raise ValueError(f"Khóa cấu hình không được phép trong rclone.conf: {ln.split()[0]}")
    found_types = [t.strip().lower() for t in re.findall(r"(?mi)^\s*type\s*[:=]\s*([^\r\n#;]+)", txt)]
    bad_types = [t for t in found_types if t not in allowed_types]
    if bad_types or not found_types:
        raise ValueError(f"Chỉ cho phép remote cloud ({', '.join(sorted(allowed_types))}), từ chối: {', '.join(bad_types) or 'thiếu type'}!")
    if "[gdrive]" in txt:
        return txt + "\n"
    m = re.search(r"^\s*\[([^\]]+)\]", txt, flags=re.M)
    if m and "type = drive" in txt:
        txt = re.sub(r"^\s*\[" + re.escape(m.group(1)) + r"\]", "[gdrive]", txt, count=1, flags=re.M)
        return txt + "\n"
    raise ValueError('Nội dung không hợp lệ! Hãy dán Token JSON từ lệnh `rclone authorize "drive"` hoặc nội dung file `rclone.conf` có mục [gdrive].')



# ==============================================================================
# TELEGRAM MUSIC SYNC (4-Stream Turbo — Integrated into TBV Drive Sync v2.2.3)
# ==============================================================================
try:
    import asyncio
    from pathlib import Path
    from telethon import TelegramClient, events
    from telethon.errors import SessionPasswordNeededError
    from telethon.tl.types import DocumentAttributeAudio, DocumentAttributeFilename
    HAS_TELETHON = True
except Exception:
    HAS_TELETHON = False

TG_CFG_FILE = os.path.join(DATA_DIR, "telegram_sync.json")
TG_SESSION_BASE = os.path.join(DATA_DIR, "tbv_tg_session")
TG_AUDIO_EXTS = (
    ".flac", ".wav", ".mp3", ".m4a", ".aac", ".ogg", ".opus",
    ".wma", ".dsf", ".dff", ".ape", ".wv", ".aiff", ".aif"
)


def _tg_sanitize(s, max_len=140):
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", str(s or "")).strip()
    s = re.sub(r"\s+", " ", s).strip(" .")
    return s[:max_len]


def _tg_parse_album_caption(text):
    if not text:
        return ""
    m_alb = re.search(r"Album\s*:\s*([^\n\r]+)", text, flags=re.I)
    m_art = re.search(r"Artist\s*:\s*([^\n\r]+)", text, flags=re.I)
    m_qual = re.search(r"Quality\s*:\s*([^\n\r]+)", text, flags=re.I)
    if not m_alb:
        return ""
    alb = _tg_sanitize(m_alb.group(1), 80)
    art = _tg_sanitize(m_art.group(1), 50) if m_art else ""
    q_tag = ""
    if m_qual:
        ql = m_qual.group(1)
        if "24-bit" in ql or "Hi-Res" in ql or "24bit" in ql.lower():
            q_tag = " [Hi-Res 24-bit]"
        elif "32-bit" in ql:
            q_tag = " [Hi-Res 32-bit]"
        elif "DSD" in ql.upper():
            q_tag = " [DSD]"
    base = f"{art} - {alb}" if art else alb
    return _tg_sanitize(base + q_tag, 140)


def _tg_probe_album_folder(filepath):
    try:
        out = subprocess.check_output(
            ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", str(filepath)],
            timeout=5, stderr=subprocess.DEVNULL
        )
        tags = (json.loads(out.decode("utf-8", errors="ignore") or "{}").get("format") or {}).get("tags") or {}
        low = {k.lower(): str(v).strip() for k, v in tags.items() if str(v or "").strip()}
        alb = low.get("album", "")
        art = low.get("album_artist") or low.get("artist") or ""
        if alb and art:
            return _tg_sanitize(f"{art} - {alb}", 140)
        if alb:
            return _tg_sanitize(alb, 140)
        if art:
            return _tg_sanitize(art, 140)
    except Exception:
        pass
    return ""


def _tg_extract_audio_filename(msg):
    doc = getattr(msg, "document", None)
    if not doc:
        return ("", False)
    fname = ""
    is_audio = False
    performer = ""
    title = ""
    for attr in (doc.attributes or []):
        if isinstance(attr, DocumentAttributeFilename):
            fname = attr.file_name or ""
        elif isinstance(attr, DocumentAttributeAudio):
            is_audio = True
            performer = getattr(attr, "performer", "") or ""
            title = getattr(attr, "title", "") or ""
    mime = (getattr(doc, "mime_type", "") or "").lower()
    if mime.startswith("audio/"):
        is_audio = True
    if fname and fname.lower().endswith(TG_AUDIO_EXTS):
        is_audio = True
    if not is_audio:
        return ("", False)
    if not fname:
        ext = ".flac" if "flac" in mime else (".wav" if "wav" in mime else ".mp3")
        base = f"{performer} - {title}".strip(" -") or f"track_{msg.id}"
        fname = _tg_sanitize(base, 120) + ext
    else:
        fname = _tg_sanitize(fname, 150)
    return (fname, True)


class TelegramSyncManager:
    def __init__(self):
        self.lock = threading.Lock()
        self.logs = deque(maxlen=150)
        self.cfg = self._load_cfg()
        self.state = {
            "connected": False,
            "connecting": False,
            "user": "",
            "manual_album": self.cfg.get("manual_album", ""),
            "last_caption_album": "",
            "last_caption_ts": 0.0,
            "downloaded_count": 0,
            "downloaded_bytes": 0,
            "active_downloads": 0,
            "queue_size": 0,
            "last_album": "",
            "last_error": "",
            "awaiting_otp": False,
            "awaiting_2fa": False,
        }
        self.loop = None
        self.client = None
        self.dl_queue = None
        self.stop_event = None
        self._phone_code_hash = ""
        self._pending_phone = ""
        if HAS_TELETHON and self.cfg.get("enabled") and self.cfg.get("api_id") and self.cfg.get("api_hash") and os.path.isfile(TG_SESSION_BASE + ".session"):
            self.start_listener()

    def _log(self, msg):
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        with self.lock:
            self.logs.append(line)
        print(f"[TBV TG] {msg}", flush=True)

    def _load_cfg(self):
        default_dest = _default_destinations()[0]["id"]
        cfg = {
            "enabled": True,
            "api_id": "",
            "api_hash": "",
            "phone": "",
            "dest_id": default_dest,
            "sub_path": "NHAC/Telegram",
            "manual_album": "",
        }
        if os.path.isfile(TG_CFG_FILE):
            try:
                loaded = json.loads(open(TG_CFG_FILE, "r", encoding="utf-8").read() or "{}")
                if isinstance(loaded, dict):
                    cfg.update(loaded)
            except Exception:
                pass
        return cfg

    def _save_cfg(self):
        _write_text_atomic_600(TG_CFG_FILE, json.dumps(self.cfg, ensure_ascii=False, indent=2))

    @staticmethod
    def _get_tg_stage_dir():
        candidates = []
        nas_env = os.environ.get("TBV_NAS_ROOT", "").strip()
        if not IS_HA_ADDON and nas_env:
            candidates.append(Path(nas_env) / ".tbv_drive_sync_tmp" / "tg_stage")
        candidates.append(Path("/media") / ".tbv_drive_sync_tmp" / "tg_stage")
        candidates.append(Path("/share") / ".tbv_drive_sync_tmp" / "tg_stage")
        candidates.append(Path("/tmp/tg_stage"))
        for cand in candidates:
            base = cand.parent.parent if cand.parent.name == ".tbv_drive_sync_tmp" else cand.parent
            if not base.is_dir():
                continue
            try:
                cand.mkdir(parents=True, exist_ok=True)
                probe = cand / f".wtest_{os.getpid()}"
                probe.write_text("", encoding="utf-8")
                probe.unlink()
                return cand
            except Exception:
                continue
        fallback = Path("/tmp/tg_stage")
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback

    def _resolve_dest(self):
        did = self.cfg.get("dest_id") or ""
        dest = get_dest_by_id(did)
        if not dest:
            dest = _default_destinations()[0]
        sub = str(self.cfg.get("sub_path") or "NHAC/Telegram").replace("\\", "/").strip("/")
        return dest, sub

    def _ensure_loop(self):
        if self.loop and self.loop.is_running():
            return self.loop
        ready = threading.Event()
        def _runner():
            self.loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.loop)
            ready.set()
            self.loop.run_forever()
        t = threading.Thread(target=_runner, daemon=True)
        t.start()
        ready.wait(timeout=5)
        return self.loop

    def _run_coro(self, coro, timeout=30):
        loop = self._ensure_loop()
        fut = asyncio.run_coroutine_threadsafe(coro, loop)
        return fut.result(timeout=timeout)

    def get_status(self):
        with self.lock:
            dest, sub = self._resolve_dest()
            return {
                "has_telethon": HAS_TELETHON,
                "has_session": os.path.isfile(TG_SESSION_BASE + ".session"),
                "enabled": bool(self.cfg.get("enabled", True)),
                "api_id_set": bool(self.cfg.get("api_id")),
                "api_id": str(self.cfg.get("api_id") or ""),
                "phone": str(self.cfg.get("phone") or ""),
                "dest_id": dest["id"],
                "dest_name": dest["name"],
                "sub_path": sub,
                "manual_album": self.state["manual_album"],
                "connected": self.state["connected"],
                "connecting": self.state["connecting"],
                "user": self.state["user"],
                "downloaded_count": self.state["downloaded_count"],
                "downloaded_bytes": self.state["downloaded_bytes"],
                "active_downloads": self.state["active_downloads"],
                "queue_size": self.dl_queue.qsize() if self.dl_queue else 0,
                "last_album": self.state["last_album"],
                "last_error": self.state["last_error"],
                "awaiting_otp": self.state["awaiting_otp"],
                "awaiting_2fa": self.state["awaiting_2fa"],
                "logs": list(self.logs),
            }

    def update_settings(self, data):
        with self.lock:
            if "enabled" in data:
                self.cfg["enabled"] = bool(data["enabled"])
            if "dest_id" in data and str(data["dest_id"]).strip():
                self.cfg["dest_id"] = str(data["dest_id"]).strip()
            if "sub_path" in data:
                self.cfg["sub_path"] = str(data["sub_path"] or "").replace("\\", "/").strip("/")
            if "manual_album" in data:
                ma = _tg_sanitize(data["manual_album"], 120)
                self.cfg["manual_album"] = ma
                self.state["manual_album"] = ma
            if data.get("api_id"):
                self.cfg["api_id"] = str(data["api_id"]).strip()
            if data.get("api_hash"):
                self.cfg["api_hash"] = str(data["api_hash"]).strip()
            if data.get("phone"):
                self.cfg["phone"] = str(data["phone"]).strip()
            self._save_cfg()
        if self.cfg.get("enabled") and os.path.isfile(TG_SESSION_BASE + ".session") and not self.state["connected"]:
            self.start_listener()
        elif not self.cfg.get("enabled") and self.state["connected"]:
            self.stop_listener()
        return self.get_status()

    def send_otp(self, api_id, api_hash, phone):
        if not HAS_TELETHON:
            raise RuntimeError("Thiếu thư viện telethon trong môi trường Python!")
        api_id = int(str(api_id).strip())
        api_hash = str(api_hash).strip()
        phone = str(phone).strip()
        if not api_id or not api_hash or not phone:
            raise ValueError("Vui lòng nhập đủ API ID, API Hash và Số điện thoại (+84...)!")
        self.stop_listener()
        with self.lock:
            self.cfg["api_id"] = str(api_id)
            self.cfg["api_hash"] = api_hash
            self.cfg["phone"] = phone
            self.state["last_error"] = ""
            self._save_cfg()

        async def _do():
            if self.client:
                try:
                    await self.client.disconnect()
                except Exception:
                    pass
            self.client = TelegramClient(TG_SESSION_BASE, api_id, api_hash)
            await self.client.connect()
            if await self.client.is_user_authorized():
                me = await self.client.get_me()
                return ("already", f"{me.first_name or ''} (@{me.username or ''})".strip())
            res = await self.client.send_code_request(phone)
            return ("sent", res.phone_code_hash)

        kind, val = self._run_coro(_do(), timeout=30)
        if kind == "already":
            self.state["awaiting_otp"] = False
            self.state["awaiting_2fa"] = False
            self._log(f"Đã có sẵn phiên đăng nhập: {val}")
            self.start_listener()
            return {"status": "authorized", "message": f"Đã đăng nhập sẵn: {val}"}
        self._phone_code_hash = val
        self._pending_phone = phone
        self.state["awaiting_otp"] = True
        self.state["awaiting_2fa"] = False
        self._log(f"Đã gửi mã OTP tới Telegram của số {phone}")
        return {"status": "otp_sent", "message": "Đã gửi mã OTP vào ứng dụng Telegram của bạn!"}

    def verify_otp(self, code, password_2fa=""):
        if not self.client:
            raise RuntimeError("Hãy bấm 'Gửi mã OTP' trước!")
        code = str(code or "").strip()
        password_2fa = str(password_2fa or "")

        async def _do():
            try:
                if self.state.get("awaiting_2fa") and password_2fa:
                    await self.client.sign_in(password=password_2fa)
                else:
                    if not code:
                        raise ValueError("Vui lòng nhập mã OTP!")
                    await self.client.sign_in(
                        phone=self._pending_phone,
                        code=code,
                        phone_code_hash=self._phone_code_hash,
                    )
                me = await self.client.get_me()
                return ("ok", f"{me.first_name or ''} (@{me.username or ''})".strip())
            except SessionPasswordNeededError:
                if password_2fa:
                    await self.client.sign_in(password=password_2fa)
                    me = await self.client.get_me()
                    return ("ok", f"{me.first_name or ''} (@{me.username or ''})".strip())
                return ("need_2fa", "Tài khoản có bật bảo mật 2 lớp (2FA). Nhập thêm mật khẩu 2FA rồi bấm Xác nhận!")

        status, msg = self._run_coro(_do(), timeout=30)
        if status == "need_2fa":
            self.state["awaiting_2fa"] = True
            return {"status": "need_2fa", "message": msg}
        self.state["awaiting_otp"] = False
        self.state["awaiting_2fa"] = False
        self.cfg["enabled"] = True
        self._save_cfg()
        self._log(f"Đăng nhập thành công: {msg}")
        self.start_listener()
        return {"status": "authorized", "message": f"Đăng nhập Telegram thành công: {msg}"}

    def logout(self):
        self.stop_listener()
        for ext in (".session", ".session-journal"):
            p = TG_SESSION_BASE + ext
            if os.path.isfile(p):
                try:
                    os.remove(p)
                except Exception:
                    pass
        with self.lock:
            self.state["connected"] = False
            self.state["user"] = ""
            self.state["awaiting_otp"] = False
            self.state["awaiting_2fa"] = False
        self._log("Đã đăng xuất và xóa phiên Telegram.")

    def stop_listener(self):
        async def _stop():
            if self.stop_event:
                self.stop_event.set()
            if self.client:
                try:
                    await self.client.disconnect()
                except Exception:
                    pass
                self.client = None
        if self.loop and self.loop.is_running():
            try:
                self._run_coro(_stop(), timeout=8)
            except Exception:
                pass
        self.state["connected"] = False
        self.state["connecting"] = False

    def start_listener(self):
        if not HAS_TELETHON:
            self.state["last_error"] = "Thiếu thư viện telethon"
            return
        if not self.cfg.get("api_id") or not self.cfg.get("api_hash") or not os.path.isfile(TG_SESSION_BASE + ".session"):
            return
        if self.state["connecting"] or self.state["connected"]:
            return
        self.state["connecting"] = True
        self.state["last_error"] = ""
        loop = self._ensure_loop()
        asyncio.run_coroutine_threadsafe(self._listener_main(), loop)

    async def _worker_loop(self):
        while not self.stop_event.is_set():
            try:
                item = await asyncio.wait_for(self.dl_queue.get(), timeout=1.0)
            except asyncio.TimeoutError:
                continue
            try:
                dest, sub = self._resolve_dest()
                is_local = (dest.get("kind") == "local")
                if is_local:
                    safe_p, _ = safe_local_path(dest["path"], sub)
                    root_dir = Path(safe_p)
                else:
                    root_dir = self._get_tg_stage_dir()
                root_dir.mkdir(parents=True, exist_ok=True)

                kind = item["kind"]
                msg = item["msg"]
                if kind == "cover":
                    album_name = item["album"]
                    if is_local:
                        folder = root_dir / album_name
                        folder.mkdir(parents=True, exist_ok=True)
                        cover_path = folder / "Cover.jpg"
                        await self.client.download_media(msg, file=str(cover_path))
                        self._log(f"🖼️ Lưu ảnh bìa: {album_name}/Cover.jpg")
                    else:
                        tmp_cov = root_dir / f"cover_{msg.id}.jpg"
                        try:
                            await self.client.download_media(msg, file=str(tmp_cov))
                            smb_tgt = smb_rclone_target(dest, sub, f"{album_name}/Cover.jpg")
                            await asyncio.to_thread(subprocess.check_call, ["rclone", "moveto", str(tmp_cov), smb_tgt], timeout=300)
                            self._log(f"🖼️ Đã đẩy ảnh bìa lên NAS SMB: {album_name}/Cover.jpg")
                        finally:
                            if tmp_cov.is_file():
                                try:
                                    tmp_cov.unlink()
                                except Exception:
                                    pass
                elif kind == "audio":
                    fname = item["fname"]
                    expected_size = int(getattr(msg.document, "size", 0) or 0)
                    hint_album = item.get("album_hint") or ""
                    tmp_dir = root_dir / "_downloading"
                    tmp_dir.mkdir(parents=True, exist_ok=True)

                    if is_local and hint_album:
                        tf = root_dir / hint_album / fname
                        if tf.is_file() and expected_size > 0 and abs(tf.stat().st_size - expected_size) < 1024:
                            self._log(f"⏭️ Bỏ qua (đã có): {hint_album}/{fname}")
                            continue

                    tmp_file = tmp_dir / f"{msg.id}_{fname}"
                    self.state["active_downloads"] += 1
                    try:
                        mb = expected_size / (1024 * 1024)
                        self._log(f"⬇️ Đang tải: {fname} ({mb:.1f} MB)")
                        t0 = time.time()
                        await self.client.download_media(msg, file=str(tmp_file))
                        dt = max(0.1, time.time() - t0)
                        sz = tmp_file.stat().st_size if tmp_file.is_file() else 0
                        final_album = hint_album or (await asyncio.to_thread(_tg_probe_album_folder, tmp_file)) or "Nhac_Le"
                        if is_local:
                            target_dir = root_dir / final_album
                            target_dir.mkdir(parents=True, exist_ok=True)
                            shutil.move(str(tmp_file), str(target_dir / fname))
                        else:
                            smb_tgt = smb_rclone_target(dest, sub, f"{final_album}/{fname}")
                            await asyncio.to_thread(subprocess.check_call, ["rclone", "moveto", str(tmp_file), smb_tgt], timeout=300)
                        self.state["downloaded_count"] += 1
                        self.state["downloaded_bytes"] += sz
                        self.state["last_album"] = final_album
                        spd = (sz / (1024 * 1024)) / dt
                        self._log(f"✅ Xong: {final_album}/{fname} ({sz/(1024*1024):.1f} MB @ {spd:.1f} MB/s)")
                    finally:
                        if tmp_file.is_file():
                            try:
                                tmp_file.unlink()
                            except Exception:
                                pass
                        self.state["active_downloads"] = max(0, self.state["active_downloads"] - 1)

                    if self.dl_queue.empty() and self.state["active_downloads"] == 0:
                        dest_lbl = f"{dest['name']}/{sub}/{self.state['last_album']}".strip("/")
                        await self.client.send_message(
                            "me",
                            f"✅ TBV Drive Sync đã tải xong toàn bộ hàng đợi Telegram!\n📁 Thư mục: `{dest_lbl}`\n🎵 Tổng phiên: {self.state['downloaded_count']} bài ({self.state['downloaded_bytes']/(1024*1024):.1f} MB)"
                        )
            except Exception as e:
                self._log(f"⚠️ Lỗi tải Telegram: {e}")
            finally:
                self.dl_queue.task_done()

    async def _listener_main(self):
        try:
            self.stop_event = asyncio.Event()
            self.dl_queue = asyncio.Queue()
            api_id = int(self.cfg["api_id"])
            api_hash = str(self.cfg["api_hash"])
            if self.client:
                try:
                    await self.client.disconnect()
                except Exception:
                    pass
            self.client = TelegramClient(TG_SESSION_BASE, api_id, api_hash)
            await self.client.connect()
            if not await self.client.is_user_authorized():
                self.state["connected"] = False
                self.state["connecting"] = False
                self.state["last_error"] = "Phiên Telegram chưa đăng nhập hoặc đã hết hạn."
                return
            me = await self.client.get_me()
            uname = f"{me.first_name or ''} (@{me.username or ''})".strip()
            self.state["user"] = uname
            self.state["connected"] = True
            self.state["connecting"] = False
            self._log(f"Đã kết nối: {uname} — Đang lắng nghe Saved Messages (4 luồng Turbo)")

            workers = [asyncio.create_task(self._worker_loop()) for _ in range(4)]

            @self.client.on(events.NewMessage(chats="me"))
            async def on_saved_msg(event):
                msg = event.message
                txt = (msg.message or "").strip()
                if txt.startswith("/album "):
                    name = _tg_sanitize(txt[7:], 120)
                    self.state["manual_album"] = name
                    self.cfg["manual_album"] = name
                    self._save_cfg()
                    await event.reply(f"📁 Đã khóa thư mục lưu: `{name}`\nGõ `/auto` để quay lại tự động tách theo tên Album.")
                    return
                if txt == "/auto":
                    self.state["manual_album"] = ""
                    self.cfg["manual_album"] = ""
                    self.state["last_caption_album"] = ""
                    self._save_cfg()
                    await event.reply("🤖 Đã bật lại chế độ tự động tạo thư mục theo **Artist - Album**.")
                    return
                if txt == "/status":
                    dest, sub = self._resolve_dest()
                    mode = f"Thủ công ({self.state['manual_album']})" if self.state["manual_album"] else "Tự động theo Album"
                    await event.reply(
                        f"📊 **TBV Drive Sync • Telegram**\n"
                        f"• Đích: `{dest['name']}/{sub}`\n"
                        f"• Chế độ: {mode}\n"
                        f"• Đang tải: {self.state['active_downloads']}/4 bài | Chờ: {self.dl_queue.qsize()} bài\n"
                        f"• Đã tải phiên này: {self.state['downloaded_count']} bài ({self.state['downloaded_bytes']/(1024*1024):.1f} MB)"
                    )
                    return

                cap_album = _tg_parse_album_caption(txt)
                if cap_album:
                    self.state["last_caption_album"] = cap_album
                    self.state["last_caption_ts"] = time.time()
                    if msg.photo:
                        await self.dl_queue.put({"kind": "cover", "msg": msg, "album": self.state["manual_album"] or cap_album})
                    return

                fname, is_audio = _tg_extract_audio_filename(msg)
                if is_audio:
                    hint = self.state["manual_album"]
                    if not hint and self.state["last_caption_album"] and (time.time() - self.state["last_caption_ts"] < 600):
                        hint = self.state["last_caption_album"]
                    await self.dl_queue.put({"kind": "audio", "msg": msg, "fname": fname, "album_hint": hint})

            await self.client.run_until_disconnected()
            for w in workers:
                w.cancel()
        except Exception as e:
            self.state["last_error"] = str(e)
            self._log(f"⚠️ Ngắt kết nối Telegram: {e}")
        finally:
            self.state["connected"] = False
            self.state["connecting"] = False


TG_SYNC = TelegramSyncManager()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _read_json(self):
        ctype = (self.headers.get("Content-Type") or "").lower()
        if not ctype.startswith("application/json"):
            raise ValueError("Yêu cầu Content-Type: application/json")
        n = int(self.headers.get("Content-Length", "0") or 0)
        if n < 0 or n > 2 * 1024 * 1024:
            raise ValueError("Dữ liệu gửi lên quá lớn (tối đa 2MB)!")
        raw = self.rfile.read(n).decode("utf-8", errors="ignore") if n > 0 else "{}"
        return json.loads(raw or "{}")

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        qs = urllib.parse.parse_qs(parsed.query)

        if path in ("/", "/tbv_drive_sync.html", "/index.html"):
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
            return self._send_json({"success": True, "destinations": dests, "is_ha_addon": IS_HA_ADDON, "remotes": list_rclone_remotes()})

        if path == "/api/telegram/status":
            return self._send_json({"success": True, **TG_SYNC.get_status()})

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

        if path == "/api/telegram/settings":
            try:
                return self._send_json({"success": True, **TG_SYNC.update_settings(body)})
            except Exception as e:
                return self._send_json({"success": False, "message": str(e)}, 400)

        if path == "/api/telegram/send-otp":
            try:
                res = TG_SYNC.send_otp(body.get("api_id", ""), body.get("api_hash", ""), body.get("phone", ""))
                return self._send_json({"success": True, **res, "tg": TG_SYNC.get_status()})
            except Exception as e:
                return self._send_json({"success": False, "message": str(e)}, 400)

        if path == "/api/telegram/verify-otp":
            try:
                res = TG_SYNC.verify_otp(body.get("code", ""), body.get("password", ""))
                return self._send_json({"success": True, **res, "tg": TG_SYNC.get_status()})
            except Exception as e:
                return self._send_json({"success": False, "message": str(e)}, 400)

        if path == "/api/telegram/logout":
            try:
                TG_SYNC.logout()
                return self._send_json({"success": True, "message": "Đã đăng xuất Telegram!", "tg": TG_SYNC.get_status()})
            except Exception as e:
                return self._send_json({"success": False, "message": str(e)}, 400)

        if path == "/api/rclone-config":
            try:
                conf_txt = normalize_rclone_input(body.get("content", ""))
                _write_text_atomic_600(RCLONE_CONF, conf_txt)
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


        if path == "/api/cloud-remote":
            provider = str(body.get("provider") or "").strip().lower()
            rname = re.sub(r"[^a-zA-Z0-9_-]", "", str(body.get("name") or provider).strip().lower())
            if provider not in ("mega", "onedrive", "dropbox") or not rname or rname == "gdrive" or rname.startswith("-"):
                return self._send_json({"success": False, "message": "Chọn nhà cung cấp hợp lệ (mega, onedrive, dropbox)."}, 400)
            try:
                if provider == "mega":
                    user = str(body.get("user") or "").strip()
                    if any(c in user for c in ("\r", "\n")):
                        return self._send_json({"success": False, "message": "Email MEGA không hợp lệ!"}, 400)
                    pw = str(body.get("pass") or "")
                    if not user or not pw:
                        return self._send_json({"success": False, "message": "Nhập đủ Email và Mật khẩu MEGA.nz!"}, 400)
                    obs = rclone_obscure(pw)
                    upsert_rclone_section(rname, ["type = mega", f"user = {user}", f"pass = {obs}"])
                else:
                    tok_raw = str(body.get("token") or "").strip()
                    if not tok_raw.startswith("{") or "access_token" not in tok_raw:
                        return self._send_json({"success": False, "message": f'Dán đúng đoạn Token JSON từ lệnh rclone authorize "{provider}"!'}, 400)
                    tok_compact = json.dumps(json.loads(tok_raw), separators=(",", ":"))
                    lines = [f"type = {provider}", f"token = {tok_compact}"]
                    if provider == "onedrive":
                        lines.append("drive_type = personal")
                    upsert_rclone_section(rname, lines)
                subprocess.check_output(
                    ["rclone", "--config", RCLONE_CONF, "lsd", f"{rname}:", "--max-depth", "1"],
                    stderr=subprocess.STDOUT, timeout=20
                )
                return self._send_json({"success": True, "message": f"Đã kết nối {provider.upper()} ({rname}:) thành công!", "remotes": list_rclone_remotes()})
            except subprocess.CalledProcessError as e:
                msg = (e.output or b"").decode("utf-8", errors="ignore")[-250:]
                return self._send_json({"success": False, "message": f"Lưu cấu hình xong nhưng test kết nối lỗi: {msg}"}, 400)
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
                rp = os.path.realpath(p)
                cand_roots = ["/media", "/share"]
                nas_env = os.environ.get("TBV_NAS_ROOT", "").strip()
                if nas_env:
                    cand_roots.append(nas_env)
                elif not IS_HA_ADDON:
                    cand_roots.append("/mnt/Nas")
                allowed_roots = [os.path.realpath(r) for r in cand_roots if os.path.isdir(r)]
                if not any(rp == r or rp.startswith(r + os.sep) for r in allowed_roots):
                    return self._send_json({"success": False, "message": "Chỉ cho phép thêm thư mục nằm trong /media, /share hoặc kho NAS được cấu hình!"}, 403)
                new_d = {"id": "local_" + uuid.uuid4().hex[:6], "kind": "local", "name": name, "path": rp, "builtin": False}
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
            name = re.sub(r'[\\/:*?"<>|]+', "", str(body.get("name", "")).strip())
            if not dest or not name or name in (".", ".."):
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
                fname = fetch_gdrive_folder_name(fid)
                return self._send_json({"success": True, "id": fid, "kind": "folder", "folder_name": fname, "items": items[:120]})
            except subprocess.CalledProcessError as e:
                msg = (e.output or b"").decode("utf-8", errors="ignore")[-400:]
                return self._send_json({"success": False, "message": msg or "Không đọc được thư mục Drive"}, 400)
            except Exception as e:
                return self._send_json({"success": False, "message": str(e)}, 400)

        if path == "/api/start":
            mode = body.get("mode", "nas")
            flt = body.get("filter", "media_safe")
            gdrive_dest = body.get("gdrive_dest", "")
            dest_id = body.get("dest_id", "")
            nas_path = body.get("nas_path", "")
            nas_sub = body.get("nas_sub", "")
            keep_root_folder = bool(body.get("keep_root_folder", True))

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
                    specs.append(build_job_spec(ln, mode, flt, gdrive_dest, dest_id, nas_path, nas_sub, keep_root_folder=keep_root_folder, multi_link=(len(link_list) > 1)))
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
                        def _force_kill(proc):
                            time.sleep(4)
                            try:
                                if proc.poll() is None:
                                    proc.kill()
                            except Exception:
                                pass
                        threading.Thread(target=_force_kill, args=(p,), daemon=True).start()
                        JOB["logs"].append(f"[{time.strftime('%H:%M:%S')}] ⏹ Đã gửi lệnh dừng tác vụ hiện tại...")
                    except Exception:
                        pass
            return self._send_json({"success": True})

        self._send_json({"success": False, "message": "Not found"}, 404)


if __name__ == "__main__":
    print(f"[TBV Drive Sync v2.2.3] Mode={'HA_ADDON' if IS_HA_ADDON else 'STANDALONE'} Port={PORT} Data={DATA_DIR}", flush=True)
    class _TBVServer(ThreadingHTTPServer):
        daemon_threads = True
    _TBVServer(("0.0.0.0", PORT), Handler).serve_forever()
