#!/usr/bin/env python3
"""TBV Media v2.6.0 — Unified Media Center
Runs identically as:
  - Home Assistant Add-on (auto-detected via SUPERVISOR_TOKEN, port 8099, Ingress)
  - Standalone Server on LXC 102 / Linux (port 8097, Nginx auth_request multi-user isolation)
"""
import asyncio
import ipaddress
import hashlib
import json
import mimetypes
import os
import random
import re
import shutil
import socket
import time
import datetime as _dt
import subprocess
import unicodedata
from datetime import datetime, timezone
import urllib.parse
import uuid
from aiohttp import web, ClientSession, ClientTimeout, TCPConnector

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SUPERVISOR_TOKEN = os.environ.get("SUPERVISOR_TOKEN", "").strip()
IS_HA_ADDON = bool(SUPERVISOR_TOKEN)

if IS_HA_ADDON:
    DATA_DIR = "/data"
    PORT = int(os.environ.get("TBV_MEDIA_PORT", "8099"))
    STATIC_INDEX = "/app/static/tbv-media.html"
    if not os.path.isfile(STATIC_INDEX):
        STATIC_INDEX = "/app/static/index.html"
else:
    DATA_DIR = os.environ.get("TBV_MEDIA_DATA", os.path.join(BASE_DIR, "data"))
    PORT = int(os.environ.get("TBV_MEDIA_PORT", "8097"))
    STATIC_INDEX = os.path.join(BASE_DIR, "static", "tbv-media.html")
    for _cand in (
        os.path.join(BASE_DIR, "static", "tbv-media.html"),
        os.path.join(BASE_DIR, "tbv-media.html"),
        os.path.join(BASE_DIR, "static", "index.html"),
        os.path.join(BASE_DIR, "index.html"),
    ):
        if os.path.isfile(_cand):
            STATIC_INDEX = _cand
            break

OPTIONS_FILE = os.path.join(DATA_DIR, "options.json")
STATE_FILE = os.path.join(DATA_DIR, "tbv_media_state.json")
LEGACY_MUSIC_STATE = os.path.join(DATA_DIR, "tbv_music_state.json")
HISTORY_FILE = os.path.join(DATA_DIR, "tbv_media_history.json")
_HISTORY_MAX_DAYS = 30
_HISTORY_MAX_ITEMS = 1500
_VN_TZ = _dt.timezone(_dt.timedelta(hours=7))

AUDIO_EXTS = (".mp3", ".flac", ".wav", ".m4a", ".aac", ".ogg", ".opus", ".wma", ".dsf", ".dff", ".ape", ".wv", ".aiff", ".aif")
VIDEO_EXTS = (".mp4", ".mkv", ".webm", ".mov", ".m4v", ".avi")
MEDIA_EXTS = AUDIO_EXTS + VIDEO_EXTS
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp")
_CACHE_BASE = "/mnt/Nas/.tbv_media_cache" if os.path.isdir("/mnt/Nas") else "/tmp/tbv_media_cache"
_ART_CACHE_DIR = os.environ.get("TBV_MEDIA_ART_CACHE_DIR", os.path.join(_CACHE_BASE, "art"))
_YT_VID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def _is_valid_yt_vid(vid):
    return bool(_YT_VID_RE.fullmatch(str(vid or "")))
_ART_MISS_CACHE = {}  # (key) -> ts
_ART_LOCKS = {}

FEED_CATEGORIES = {
    "trending": [
        "mv ca nhạc việt nam mới nhất official",
        "top nhạc việt hot trend mới ra mắt",
        "nhạc trẻ việt nam triệu view hay nhất",
        "bảng xếp hạng vpop mới nhất official mv",
        "live session acoustic nhạc việt hay nhất",
        "nhạc phim việt nam ost hay nhất official",
    ],
    "music": [
        "nhạc trẻ việt nam hay nhất official music video",
        "nhạc ballad việt nam nhẹ nhàng sâu lắng",
        "lofi chill nhạc việt thư giãn dễ ngủ",
        "nhạc acoustic phòng trà việt nam hay nhất",
        "nhạc hoa lời việt hay nhất tuyển chọn",
        "nhạc âu mỹ us uk bất hủ hay nhất",
    ],
    "bolero": [
        "nhạc vàng bolero hay nhất chọn lọc hải ngoại",
        "liên khúc trữ tình bolero xưa bất hủ",
        "nhạc vàng tuấn vũ chế linh giao linh hay nhất",
        "nhạc bolero lệ quyên quang lê như quỳnh",
        "nhạc quê hương trữ tình miền tây hay nhất",
        "guitar vô thường hòa tấu bolero không lời",
    ],
    "remix": [
        "nhạc trẻ remix nonstop vinahouse bass cực mạnh",
        "nhạc sàn dj việt mix mới nhất cực căng",
        "bolero remix trẻ trung sôi động",
        "nhạc tiktok remix hot trend mới nhất",
        "edm việt nam remix chạy bộ lái xe",
        "nonstop việt mix tuyển chọn hay nhất",
    ],
    "entertainment": [
        "giải trí gameshow hài việt nam mới nhất",
        "ẩm thực đường phố review món ngon việt nam",
        "du lịch khám phá thiên nhiên việt nam vlog",
        "hài kịch sân khấu việt nam cười bể bụng",
        "thử thách sinh tồn khám phá hay nhất",
        "phim ngắn hài hước gia đình việt nam",
    ],
    "news": [
        "tin tức thời sự việt nam hôm nay vtv",
        "bản tin kinh tế tài chính việt nam mới nhất",
        "tin tức thế giới quốc tế nóng nhất hôm nay",
        "thời sự 24h chuyển động vtv mới nhất",
        "bản tin thể thao bóng đá việt nam hôm nay",
    ],
    "tech": [
        "công nghệ điện tử nhà thông minh việt nam",
        "đánh giá điện thoại laptop công nghệ mới nhất",
        "diy điện tử chế tạo năng lượng mặt trời",
        "xe ô tô điện đánh giá xe mới nhất việt nam",
        "thủ thuật máy tính mạng homelab công nghệ",
    ],
}

RADIO_STATIONS = [
    {"id": "vov1", "title": "VOV1 — Thời sự", "channel": "Đài Tiếng nói Việt Nam", "url": "https://str.vov.gov.vn/vovlive/vov1vov5Slim.sdp_aac/playlist.m3u8", "thumb": ""},
    {"id": "vov2", "title": "VOV2 — Văn hóa Đời sống", "channel": "Đài Tiếng nói Việt Nam", "url": "https://str.vov.gov.vn/vovlive/vov2.sdp_aac/playlist.m3u8", "thumb": ""},
    {"id": "vov3", "title": "VOV3 — Âm nhạc & Giải trí", "channel": "Đài Tiếng nói Việt Nam", "url": "https://str.vov.gov.vn/vovlive/vov3.sdp_aac/playlist.m3u8", "thumb": ""},
    {"id": "vovgt_hn", "title": "VOV Giao thông Hà Nội", "channel": "Đài Tiếng nói Việt Nam", "url": "https://str.vov.gov.vn/vovlive/vovGTHN.sdp_aac/playlist.m3u8", "thumb": ""},
    {"id": "vovgt_hcm", "title": "VOV Giao thông TP.HCM", "channel": "Đài Tiếng nói Việt Nam", "url": "https://str.vov.gov.vn/vovlive/vovGTHCM.sdp_aac/playlist.m3u8", "thumb": ""},
]


def load_options():
    defaults = {
        "lan_ip": "",
        "ha_url": "",
        "ha_token": "",
        "mpd_35_host": "",
        "mpd_35_port": 6600,
        "mpd_bt_host": "",
        "mpd_bt_port": 6600,
        "audio_bitrate": "192k",
        "local_media_dir": "/mnt/Nas" if os.path.isdir("/mnt/Nas") else "",
        "smb_host": "",
        "smb_share": "",
        "smb_subfolder": "",
        "smb_user": "",
        "smb_pass": "",
    }
    try:
        if os.path.isfile(OPTIONS_FILE):
            with open(OPTIONS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                defaults.update({k: v for k, v in data.items() if v not in (None, "")})
    except Exception:
        pass
    return defaults


OPTIONS = load_options()
STREAM_CACHE = {}   # (mode, vid) -> (url, ts)
FEED_CACHE = {}     # (cat_or_q, limit) -> (items, ts)


def _build_default_nas_sources():
    sources = []
    local_dir = str(OPTIONS.get("local_media_dir") or "").strip()
    if local_dir and os.path.isdir(local_dir):
        sources.append({
            "id": "local_nas",
            "name": f"NAS Cục Bộ ({local_dir})",
            "kind": "local",
            "path": local_dir,
        })
    if os.path.isdir("/media") and IS_HA_ADDON:
        sources.append({
            "id": "ha_media",
            "name": "Thư mục /media (HA)",
            "kind": "local",
            "path": "/media",
        })
    if OPTIONS.get("smb_host") and OPTIONS.get("smb_share"):
        sources.append({
            "id": "smb_default",
            "name": f"NAS SMB ({OPTIONS['smb_host']}/{OPTIONS['smb_share']})",
            "kind": "smb",
            "host": str(OPTIONS.get("smb_host") or "").strip(),
            "share": str(OPTIONS.get("smb_share") or "").strip().strip("/\\"),
            "subfolder": str(OPTIONS.get("smb_subfolder") or "").strip().strip("/\\"),
            "user": str(OPTIONS.get("smb_user") or "").strip(),
            "pass": str(OPTIONS.get("smb_pass") or ""),
        })
    return sources


def load_state():
    base = {
        "current": None,
        "queue": [],
        "current_index": -1,
        "favorites": [],
        "history": [],
        "selected_target": "mpd_bt" if IS_HA_ADDON else "browser",
        "hidden_targets": [],
        "sleep_until": 0,
        "ha": {
            "url": OPTIONS.get("ha_url", ""),
            "token": OPTIONS.get("ha_token", ""),
            "lan_ip": OPTIONS.get("lan_ip", ""),
            "mpd_35_host": OPTIONS.get("mpd_35_host", ""),
            "mpd_35_port": int(OPTIONS.get("mpd_35_port", 6600) or 6600),
            "mpd_bt_host": OPTIONS.get("mpd_bt_host", ""),
            "mpd_bt_port": int(OPTIONS.get("mpd_bt_port", 6600) or 6600),
        },
        "nas_sources": [],
        "iptv_sources": [],
        "iptv_meta": {"custom_groups": [], "group_renames": {}, "channel_overrides": {}, "channel_order": []},
        "users": {},
    }
    src_file = STATE_FILE if os.path.isfile(STATE_FILE) else (LEGACY_MUSIC_STATE if os.path.isfile(LEGACY_MUSIC_STATE) else None)
    if src_file:
        try:
            with open(src_file, "r", encoding="utf-8") as f:
                saved = json.load(f)
                if isinstance(saved, dict):
                    base.update(saved)
        except Exception:
            pass
    if not isinstance(base.get("ha"), dict):
        base["ha"] = {}
    for k, dv in [
        ("url", OPTIONS.get("ha_url", "")),
        ("token", OPTIONS.get("ha_token", "")),
        ("lan_ip", OPTIONS.get("lan_ip", "")),
        ("mpd_35_host", OPTIONS.get("mpd_35_host", "")),
        ("mpd_35_port", int(OPTIONS.get("mpd_35_port", 6600) or 6600)),
        ("mpd_bt_host", OPTIONS.get("mpd_bt_host", "")),
        ("mpd_bt_port", int(OPTIONS.get("mpd_bt_port", 6600) or 6600)),
    ]:
        base["ha"].setdefault(k, dv)
    if not isinstance(base.get("users"), dict):
        base["users"] = {}
    # Migrate legacy single smb dict into nas_sources if needed
    if not isinstance(base.get("nas_sources"), list) or len(base["nas_sources"]) == 0:
        defaults = _build_default_nas_sources()
        legacy_smb = base.get("smb")
        if isinstance(legacy_smb, dict) and legacy_smb.get("host") and legacy_smb.get("share"):
            replaced = False
            for s in defaults:
                if s.get("kind") == "smb":
                    s.update({
                        "host": str(legacy_smb.get("host") or "").strip(),
                        "share": str(legacy_smb.get("share") or "").strip().strip("/\\"),
                        "subfolder": str(legacy_smb.get("subfolder") or "").strip().strip("/\\"),
                        "user": str(legacy_smb.get("user") or "").strip(),
                        "pass": str(legacy_smb.get("pass") or ""),
                    })
                    replaced = True
                    break
            if not replaced:
                defaults.append({
                    "id": "smb_default",
                    "name": f"NAS SMB ({legacy_smb['host']}/{legacy_smb['share']})",
                    "kind": "smb",
                    "host": str(legacy_smb.get("host") or "").strip(),
                    "share": str(legacy_smb.get("share") or "").strip().strip("/\\"),
                    "subfolder": str(legacy_smb.get("subfolder") or "").strip().strip("/\\"),
                    "user": str(legacy_smb.get("user") or "").strip(),
                    "pass": str(legacy_smb.get("pass") or ""),
                })
        base["nas_sources"] = defaults
    return base


STATE = load_state()


def save_state():
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = STATE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(STATE, f, ensure_ascii=False, indent=2)
        os.chmod(tmp, 0o600)
        os.replace(tmp, STATE_FILE)
    except Exception:
        pass


def get_req_auth(request):
    """Identify Admin vs Guest from Nginx auth_request headers (X-TBV-Role / X-TBV-User).
    In HA Add-on mode or direct LAN access without X-TBV-Role header, caller is Admin.
    """
    if IS_HA_ADDON:
        return True, "admin"
    role = (request.headers.get("X-TBV-Role") or "").strip().lower()
    user = (request.headers.get("X-TBV-User") or "").strip().lower()
    if role == "user":
        return False, user or "guest"
    return True, user or "admin"


def get_user_bucket(is_admin, user_key):
    if is_admin:
        return STATE
    users = STATE.setdefault("users", {})
    bucket = users.get(user_key)
    if not isinstance(bucket, dict):
        bucket = {"current": None, "queue": [], "favorites": [], "sleep_until": 0}
        users[user_key] = bucket
    return bucket


def get_ha_cfg():
    ha = STATE.get("ha") if isinstance(STATE.get("ha"), dict) else {}
    return {
        "url": str(ha.get("url") or OPTIONS.get("ha_url") or "").strip().rstrip("/"),
        "token": str(ha.get("token") or OPTIONS.get("ha_token") or "").strip(),
        "lan_ip": str(ha.get("lan_ip") or OPTIONS.get("lan_ip") or "").strip(),
        "mpd_35_host": str(ha.get("mpd_35_host") if ha.get("mpd_35_host") is not None else OPTIONS.get("mpd_35_host") or "").strip(),
        "mpd_35_port": int(ha.get("mpd_35_port") or OPTIONS.get("mpd_35_port") or 6600),
        "mpd_bt_host": str(ha.get("mpd_bt_host") if ha.get("mpd_bt_host") is not None else OPTIONS.get("mpd_bt_host") or "").strip(),
        "mpd_bt_port": int(ha.get("mpd_bt_port") or OPTIONS.get("mpd_bt_port") or 6600),
    }


async def mpd_command(host, port, commands):
    reader, writer = await asyncio.wait_for(asyncio.open_connection(host, int(port)), timeout=4.0)
    try:
        banner = await asyncio.wait_for(reader.readline(), timeout=3.0)
        if not banner.startswith(b"OK MPD"):
            raise RuntimeError("Invalid MPD banner")
        out = {}
        for cmd in commands:
            writer.write((cmd + "\n").encode("utf-8"))
            await writer.drain()
            while True:
                line = await asyncio.wait_for(reader.readline(), timeout=4.0)
                if not line:
                    break
                text = line.decode("utf-8", errors="ignore").strip()
                if text == "OK":
                    break
                if text.startswith("ACK "):
                    raise RuntimeError(text)
                if ":" in text:
                    k, v = text.split(":", 1)
                    out[k.strip()] = v.strip()
        writer.write(b"close\n")
        await writer.drain()
        return out
    finally:
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass


def get_mpd_endpoint(target_id):
    cfg = get_ha_cfg()
    if target_id == "mpd_35" and cfg["mpd_35_host"]:
        return cfg["mpd_35_host"], int(cfg["mpd_35_port"])
    if target_id == "mpd_bt" and cfg["mpd_bt_host"]:
        return cfg["mpd_bt_host"], int(cfg["mpd_bt_port"])
    return None


async def ha_api(method, path, payload=None, override_url=None, override_token=None):
    if SUPERVISOR_TOKEN and not override_url:
        base_url = "http://supervisor/core/api"
        token = SUPERVISOR_TOKEN
    else:
        cfg = get_ha_cfg()
        ha_url = (override_url if override_url is not None else cfg["url"]).rstrip("/")
        token = override_token if override_token is not None else cfg["token"]
        if not ha_url or not token:
            return None
        base_url = f"{ha_url}/api"
    url = f"{base_url}{path}"
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    timeout = ClientTimeout(total=8)
    try:
        async with ClientSession(timeout=timeout) as sess:
            async with sess.request(method, url, headers=headers, json=payload) as resp:
                if resp.status >= 400:
                    return None
                return await resp.json()
    except Exception:
        return None


async def detect_lan_ip():
    cfg = get_ha_cfg()
    if cfg["lan_ip"]:
        return cfg["lan_ip"]
    if SUPERVISOR_TOKEN:
        try:
            headers = {"Authorization": f"Bearer {SUPERVISOR_TOKEN}"}
            async with ClientSession(timeout=ClientTimeout(total=4)) as sess:
                async with sess.get("http://supervisor/network/info", headers=headers) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        for iface in (data.get("data", {}).get("interfaces") or []):
                            for addr in (iface.get("ipv4", {}).get("address") or []):
                                host_ip = addr.split("/")[0]
                                if host_ip and not host_ip.startswith("127."):
                                    return host_ip
        except Exception:
            pass
    # Standalone Linux/LXC LAN IP detection via UDP route lookup
    for probe in ("8.8.8.8", "1.1.1.1"):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect((probe, 80))
            ip = s.getsockname()[0]
            s.close()
            if ip and not ip.startswith("127."):
                return ip
        except Exception:
            pass
    return "127.0.0.1"


async def _kill_wait(proc):
    if proc is not None and proc.returncode is None:
        try: proc.kill()
        except Exception: pass
        try: await asyncio.wait_for(proc.wait(), timeout=3)
        except Exception: pass

async def ytdlp_search(query, limit=16):
    q = query.strip()
    if not q:
        return []
    limit = max(6, min(40, int(limit)))
    cache_key = (q.lower(), limit)
    now = time.time()
    cached = FEED_CACHE.get(cache_key)
    if cached and (now - cached[1] < 900):
        return cached[0]

    is_url = bool(re.match(r"^https?://(www\.|m\.|music\.)?(youtube\.com|youtu\.be)/", q, re.I))
    target = q if is_url else f"ytsearch{limit}:{q}"
    proc = await asyncio.create_subprocess_exec(
        "yt-dlp", "--flat-playlist", "--dump-single-json", "--no-warnings", "--ignore-errors", target,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=30)
    except BaseException:
        await _kill_wait(proc)
        raise
    raw = json.loads(stdout.decode("utf-8", errors="ignore") or "{}")
    entries = raw.get("entries") if isinstance(raw.get("entries"), list) else ([raw] if raw.get("id") else [])
    results = []
    seen = set()
    for e in entries:
        if not isinstance(e, dict) or not e.get("id"):
            continue
        vid = e["id"]
        if vid in seen:
            continue
        seen.add(vid)
        dur = int(e.get("duration") or 0)
        views = int(e.get("view_count") or 0)
        results.append({
            "type": "youtube",
            "id": vid,
            "title": e.get("title") or vid,
            "channel": e.get("channel") or e.get("uploader") or "YouTube",
            "duration": dur,
            "views": views,
            "thumb": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
        })
    if len(FEED_CACHE) > 100:
        for _k, _ in sorted(FEED_CACHE.items(), key=lambda kv: kv[1][1])[:40]:
            FEED_CACHE.pop(_k, None)
    FEED_CACHE[cache_key] = (results, now)
    return results


async def resolve_yt_url(vid, mode="audio"):
    key = (mode, vid)
    now = time.time()
    cached = STREAM_CACHE.get(key)
    if cached and (now - cached[1] < 1200):
        return cached[0]
    fmt = "bestaudio/best" if mode == "audio" else "best[height<=720][ext=mp4]/18/best[ext=mp4]/best"
    proc = await asyncio.create_subprocess_exec(
        "yt-dlp", "-f", fmt, "-g", "--no-warnings", f"https://www.youtube.com/watch?v={vid}",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=25)
    except BaseException:
        await _kill_wait(proc)
        raise
    lines = [l.strip() for l in stdout.decode("utf-8", errors="ignore").splitlines() if l.strip().startswith("http")]
    if not lines:
        raise RuntimeError(stderr.decode("utf-8", errors="ignore").strip() or "Không lấy được luồng YouTube")
    STREAM_CACHE[key] = (lines[0], now)
    return lines[0]


# ===========================================================================
# MULTI-SOURCE NAS ENGINE (Local Directories + Unlimited SMB/CIFS Shares)
# ===========================================================================
def get_nas_sources():
    srcs = STATE.get("nas_sources")
    return srcs if isinstance(srcs, list) else []


def get_nas_source(src_id=None):
    srcs = get_nas_sources()
    if not srcs:
        return None
    if src_id:
        for s in srcs:
            if s.get("id") == src_id:
                return s
    return srcs[0]


def _public_nas_source(s):
    out = {
        "id": s.get("id"),
        "name": s.get("name") or s.get("id"),
        "kind": s.get("kind", "smb"),
    }
    if out["kind"] == "local":
        out["path"] = s.get("path", "")
    else:
        out["host"] = s.get("host", "")
        out["share"] = s.get("share", "")
        out["subfolder"] = s.get("subfolder", "")
        out["user"] = s.get("user", "")
        out["has_pass"] = bool(s.get("pass"))
    return out


def _local_safe_join(base_dir, rel_path):
    base_real = os.path.realpath(base_dir)
    clean = str(rel_path or "").replace("\\", "/").strip("/")
    segs = [s for s in clean.split("/") if s and s not in (".", "..")]
    if any(s.startswith(".") or s in ("@eaDir", "lost+found", "tbv_media", "tbv_drive_sync") for s in segs):
        raise RuntimeError("Đường dẫn không được phép!")
    full = os.path.realpath(os.path.join(base_real, *segs)) if segs else base_real
    if full != base_real and not full.startswith(base_real + os.sep):
        raise RuntimeError("Đường dẫn không hợp lệ!")
    return full, "/".join(segs)


def _smb_root_path(src):
    host = str(src.get("host") or "").strip()
    share = str(src.get("share") or "").strip().strip("/\\")
    sub = str(src.get("subfolder") or "").strip().strip("/\\")
    if not host or not share:
        raise RuntimeError("Chưa nhập địa chỉ IP hoặc tên Share của NAS!")
    parts = [f"\\\\{host}\\{share}"]
    if sub:
        parts.append(sub.replace("/", "\\"))
    return "\\".join(parts)


def _smb_safe_join(src, rel_path):
    base = _smb_root_path(src)
    clean = str(rel_path or "").replace("\\", "/").strip("/")
    segs = [s for s in clean.split("/") if s and s not in (".", "..")]
    if any(s.startswith(".") for s in segs):
        raise RuntimeError("Đường dẫn không được phép!")
    if not segs:
        return base, ""
    return base + "\\" + "\\".join(segs), "/".join(segs)


def _smb_register(src, reset=False):
    import smbclient
    if reset:
        try:
            smbclient.reset_connection_cache()
        except Exception:
            pass
    smbclient.register_session(
        str(src.get("host") or "").strip(),
        username=(str(src.get("user") or "").strip() or None),
        password=(str(src.get("pass") or "") or None),
    )
    return smbclient


def _pick_best_image(img_paths):
    if not img_paths:
        return None
    def _rank(p):
        bn = os.path.basename(p).lower()
        stem = os.path.splitext(bn)[0]
        if stem in ("cover", "folder", "front", "album", "poster", "thumb"):
            return (0, bn)
        if any(k in stem for k in ("cover", "front", "poster", "folder")):
            return (1, bn)
        if stem.endswith(("-6", "-7", "-1", "(1)", "_1", " 1")):
            return (2, bn)
        return (3, bn)
    img_paths.sort(key=_rank)
    return img_paths[0]


def _find_folder_cover_local(dir_path, recurse_one=False):
    try:
        imgs = []
        subdirs = []
        for entry in os.scandir(dir_path):
            name = entry.name
            if name.startswith(".") or name in ("@eaDir", "lost+found"):
                continue
            try:
                if entry.is_file(follow_symlinks=True) and name.lower().endswith(IMAGE_EXTS):
                    imgs.append(entry.path)
                elif recurse_one and entry.is_dir(follow_symlinks=True):
                    subdirs.append(entry.path)
            except OSError:
                continue
        best = _pick_best_image(imgs)
        if best:
            return best
        if recurse_one and subdirs:
            subdirs.sort(key=lambda p: os.path.basename(p).lower())
            for sd in subdirs[:8]:
                sub_cover = _find_folder_cover_local(sd, recurse_one=False)
                if sub_cover:
                    return sub_cover
    except OSError:
        pass
    return None


def _nas_art_url(src_id, rel_path, kind=""):
    q = f"./api/nas/art?src={urllib.parse.quote(str(src_id or ''))}&path={urllib.parse.quote(str(rel_path or ''))}"
    if kind:
        q += f"&kind={urllib.parse.quote(kind)}"
    return q


def _prune_art_cache(max_files=500):
    try:
        if not os.path.isdir(_ART_CACHE_DIR):
            return
        files = []
        for fn in os.listdir(_ART_CACHE_DIR):
            fp = os.path.join(_ART_CACHE_DIR, fn)
            if os.path.isfile(fp) and not fn.endswith(".tmp"):
                try:
                    files.append((os.path.getmtime(fp), fp))
                except OSError:
                    pass
        if len(files) <= max_files:
            return
        files.sort(reverse=True)
        for _, fp in files[max_files:]:
            try:
                os.remove(fp)
            except OSError:
                pass
    except Exception:
        pass


def _nas_list_sync(src, rel_path):
    folders = []
    tracks = []
    videos = []
    src_id = src.get("id")
    src_label = src.get("name") or "NAS"
    kind = src.get("kind", "smb")

    if kind == "local":
        base_dir = str(src.get("path") or "").strip()
        if not base_dir or not os.path.isdir(base_dir):
            raise RuntimeError(f"Thư mục cục bộ không tồn tại: {base_dir}")
        full_path, norm_rel = _local_safe_join(base_dir, rel_path)
        for entry in os.scandir(full_path):
            name = entry.name
            if name.startswith(".") or name in ("@eaDir", "lost+found", "tbv_media", "tbv_drive_sync"):
                continue
            child_rel = f"{norm_rel}/{name}" if norm_rel else name
            try:
                is_dir = entry.is_dir(follow_symlinks=True)
                is_file = entry.is_file(follow_symlinks=True)
            except OSError:
                continue
            if is_dir:
                has_cov = bool(_find_folder_cover_local(entry.path, recurse_one=True))
                folders.append({
                    "name": name,
                    "path": child_rel,
                    "thumb": _nas_art_url(src_id, child_rel, "folder") if has_cov else "",
                })
            elif is_file:
                low = name.lower()
                stem = os.path.splitext(name)[0]
                ext = os.path.splitext(name)[1].upper().lstrip(".")
                if low.endswith(AUDIO_EXTS):
                    tracks.append({
                        "type": "nas",
                        "src": src_id,
                        "media": "audio",
                        "id": child_rel,
                        "title": stem,
                        "channel": f"{src_label} • {ext}" + (f" • {norm_rel}" if norm_rel else ""),
                        "duration": 0,
                        "thumb": _nas_art_url(src_id, child_rel),
                    })
                elif low.endswith(VIDEO_EXTS):
                    videos.append({
                        "type": "nas",
                        "src": src_id,
                        "media": "video",
                        "id": child_rel,
                        "title": stem,
                        "channel": f"Phim • {ext}" + (f" • {norm_rel}" if norm_rel else ""),
                        "duration": 0,
                        "thumb": _nas_art_url(src_id, child_rel, "video"),
                    })
    else:
        smbclient = _smb_register(src, reset=False)
        full_path, norm_rel = _smb_safe_join(src, rel_path)
        for entry in smbclient.scandir(full_path):
            name = entry.name
            if name.startswith(".") or name in ("@eaDir", "lost+found"):
                continue
            child_rel = f"{norm_rel}/{name}" if norm_rel else name
            if entry.is_dir():
                folders.append({"name": name, "path": child_rel})
            elif entry.is_file():
                low = name.lower()
                stem = os.path.splitext(name)[0]
                ext = os.path.splitext(name)[1].upper().lstrip(".")
                if low.endswith(AUDIO_EXTS):
                    tracks.append({
                        "type": "nas",
                        "src": src_id,
                        "media": "audio",
                        "id": child_rel,
                        "title": stem,
                        "channel": f"{src_label} • {ext}" + (f" • {norm_rel}" if norm_rel else ""),
                        "duration": 0,
                        "thumb": "",
                    })
                elif low.endswith(VIDEO_EXTS):
                    videos.append({
                        "type": "nas",
                        "src": src_id,
                        "media": "video",
                        "id": child_rel,
                        "title": stem,
                        "channel": f"Phim • {ext}" + (f" • {norm_rel}" if norm_rel else ""),
                        "duration": 0,
                        "thumb": "",
                    })

    folders.sort(key=lambda x: x["name"].lower())
    tracks.sort(key=lambda x: x["title"].lower())
    videos.sort(key=lambda x: x["title"].lower())
    return {"src": src_id, "path": norm_rel, "folders": folders, "tracks": tracks, "videos": videos}


def item_stream_url(lan_ip, item, video=False, client=""):
    if item.get("type") == "radio":
        return f"http://{lan_ip}:{PORT}/stream/radio/{urllib.parse.quote(item['id'])}.mp3"
    if item.get("type") == "nas":
        src_q = urllib.parse.quote(str(item.get("src") or ""))
        path_q = urllib.parse.quote(str(item["id"]))
        if video or item.get("media") == "video":
            return f"http://{lan_ip}:{PORT}/stream/nas-video?src={src_q}&path={path_q}"
        ext_low = os.path.splitext(str(item["id"]))[1].lower()
        stream_ext = ext_low if ext_low in (".wav", ".flac", ".m4a", ".mp3") else ".flac"
        c_q = f"&client={urllib.parse.quote(client)}" if client else ""
        return f"http://{lan_ip}:{PORT}/stream/nas{stream_ext}?src={src_q}&path={path_q}{c_q}"
    vid = urllib.parse.quote(item["id"])
    if video:
        return f"http://{lan_ip}:{PORT}/stream/video/{vid}.mp4"
    return f"http://{lan_ip}:{PORT}/stream/audio/{vid}.mp3"


HA_BLE_ENTITY = ""
PLAY_META = {"started_at": 0.0, "paused_at": 0.0, "paused_total": 0.0, "last_vol": 85}


async def get_ha_player_status(entity_id):
    st = await ha_api("GET", f"/states/{entity_id}")
    if not isinstance(st, dict):
        return {"state": "offline"}
    raw_state = str(st.get("state") or "").lower()
    attrs = st.get("attributes") or {}
    if raw_state == "playing":
        mapped = "play"
    elif raw_state == "paused":
        mapped = "pause"
    elif raw_state in ("idle", "off", "standby"):
        mapped = "stop"
    else:
        mapped = raw_state

    # Real volume_level from HA (0.0..1.0 -> 0..100)
    vol = PLAY_META.get("last_vol", 85)
    if attrs.get("volume_level") is not None:
        try:
            vol = max(0, min(100, int(round(float(attrs["volume_level"]) * 100))))
            PLAY_META["last_vol"] = vol
        except Exception:
            pass

    # Real elapsed seconds from HA media_position + media_position_updated_at (fallback to local timer)
    elapsed = 0.0
    if attrs.get("media_position") is not None:
        try:
            pos = float(attrs["media_position"])
            if mapped == "play" and attrs.get("media_position_updated_at"):
                upd = datetime.fromisoformat(str(attrs["media_position_updated_at"]).replace("Z", "+00:00"))
                pos += max(0.0, (datetime.now(timezone.utc) - upd).total_seconds())
            elapsed = max(0.0, pos)
        except Exception:
            elapsed = 0.0
    elif mapped in ("play", "pause") and PLAY_META.get("started_at", 0) > 0:
        ref = PLAY_META["paused_at"] if (mapped == "pause" and PLAY_META.get("paused_at", 0) > 0) else time.time()
        elapsed = max(0.0, ref - PLAY_META["started_at"] - PLAY_META.get("paused_total", 0.0))

    dur = 0
    if attrs.get("media_duration") is not None:
        try:
            dur = int(float(attrs["media_duration"]))
        except Exception:
            dur = 0
    return {"state": mapped, "volume": vol, "elapsed": elapsed, "duration": dur}

def expand_targets(target):
    if target == "mpd_both":
        cfg = get_ha_cfg()
        out = []
        if cfg["mpd_bt_host"]:
            out.append("mpd_bt")
        elif HA_BLE_ENTITY:
            out.append(f"ha:{HA_BLE_ENTITY}")
        if cfg["mpd_35_host"]:
            out.append("mpd_35")
        return out or ["mpd_bt", "mpd_35"]
    return [target] if target else []


async def play_item_on_target(target, item, video=False):
    if target == "mpd_both":
        sub_targets = expand_targets("mpd_both")
        results = await asyncio.gather(
            *(play_item_on_target(st, item, video=False) for st in sub_targets),
            return_exceptions=True
        )
        ok_res = next((r for r in results if isinstance(r, dict) and r.get("ok")), None)
        if not ok_res:
            raise RuntimeError("Không phát được trên cả 2 loa!")
        return ok_res
    lan_ip = await detect_lan_ip()
    mpd = get_mpd_endpoint(target)
    stream_url = item_stream_url(lan_ip, item, video=video, client=("mpd" if mpd else ""))
    if mpd:
        host, port = mpd
        safe_url = stream_url.replace('"', '\\"')
        await mpd_command(host, port, ["clear", f'add "{safe_url}"', "play 0"])
        return {"ok": True, "stream_url": stream_url}
    if target.startswith("ha:"):
        entity_id = target[3:]
        mtype = "video/mp4" if (video or item.get("media") == "video") else "audio/mpeg"
        PLAY_META["started_at"] = time.time()
        PLAY_META["paused_at"] = 0.0
        PLAY_META["paused_total"] = 0.0
        await ha_api("POST", "/services/media_player/play_media", {
            "entity_id": entity_id,
            "media_content_id": stream_url,
            "media_content_type": mtype,
        })
        return {"ok": True, "stream_url": stream_url}
    return {"ok": True, "stream_url": stream_url, "browser": True}


async def control_target(target, action, volume=None, position=None):
    if target == "mpd_both":
        sub_targets = expand_targets("mpd_both")
        await asyncio.gather(
            *(control_target(st, action, volume=volume, position=position) for st in sub_targets),
            return_exceptions=True
        )
        return True
    mpd = get_mpd_endpoint(target)
    if mpd:
        host, port = mpd
        if action == "pause":
            await mpd_command(host, port, ["pause 1"])
        elif action == "resume":
            await mpd_command(host, port, ["pause 0"])
        elif action == "stop":
            await mpd_command(host, port, ["stop", "clear"])
        elif action == "volume" and volume is not None:
            v = max(0, min(100, int(volume)))
            await mpd_command(host, port, [f"setvol {v}"])
        elif action == "seek" and position is not None:
            pos = max(0.0, float(position))
            await mpd_command(host, port, [f"seekcur {pos:.1f}"])
        return True
    if target.startswith("ha:"):
        entity_id = target[3:]
        if action == "pause":
            PLAY_META["paused_at"] = time.time()
            await ha_api("POST", "/services/media_player/media_pause", {"entity_id": entity_id})
        elif action == "resume":
            if PLAY_META.get("paused_at", 0) > 0:
                PLAY_META["paused_total"] += max(0.0, time.time() - PLAY_META["paused_at"])
                PLAY_META["paused_at"] = 0.0
            await ha_api("POST", "/services/media_player/media_play", {"entity_id": entity_id})
        elif action == "stop":
            PLAY_META["started_at"] = 0.0
            PLAY_META["paused_at"] = 0.0
            PLAY_META["paused_total"] = 0.0
            await ha_api("POST", "/services/media_player/media_stop", {"entity_id": entity_id})
        elif action == "volume" and volume is not None:
            v_int = max(0, min(100, int(volume)))
            PLAY_META["last_vol"] = v_int
            v = v_int / 100.0
            await ha_api("POST", "/services/media_player/volume_set", {"entity_id": entity_id, "volume_level": v})
        elif action == "seek" and position is not None:
            pos = max(0.0, float(position))
            PLAY_META["started_at"] = time.time() - pos
            PLAY_META["paused_total"] = 0.0
            await ha_api("POST", "/services/media_player/media_seek", {"entity_id": entity_id, "seek_position": pos})
        return True
    return True


async def background_loop():
    last_state = None
    _last_hls_gc = 0.0
    while True:
        await asyncio.sleep(3)
        try:
            _now_gc = time.time()
            if _now_gc - _last_hls_gc >= 60:
                _last_hls_gc = _now_gc
                _cur_gc = STATE.get("current")
                _keep_gc = _cur_gc.get("id") if isinstance(_cur_gc, dict) else None
                await _cleanup_old_hls_audio(keep_vid=_keep_gc, force=False)
            su = float(STATE.get("sleep_until") or 0)
            if su > 0 and time.time() >= su:
                STATE["sleep_until"] = 0
                save_state()
                await control_target(STATE.get("selected_target", "browser"), "stop")
                last_state = "stop"
                continue
            target = STATE.get("selected_target", "browser")
            mpd = get_mpd_endpoint("mpd_35" if target == "mpd_both" else target)
            cur_item = STATE.get("current")
            if cur_item and cur_item.get("type") != "radio":
                cur_mpd_state = None
                if mpd:
                    st = await mpd_command(mpd[0], mpd[1], ["status"])
                    cur_mpd_state = st.get("state")
                elif target.startswith("ha:"):
                    st = await get_ha_player_status(target[3:])
                    cur_mpd_state = st.get("state")
                if cur_mpd_state is not None:
                    if last_state == "play" and cur_mpd_state == "stop" and STATE["queue"]:
                        nxt = STATE["queue"].pop(0)
                        STATE["current"] = nxt
                        save_state()
                        await play_item_on_target(target, nxt, video=False)
                        last_state = "play"
                        continue
                    last_state = cur_mpd_state
        except Exception:
            pass


# ===========================================================================
# HTTP HANDLERS
# ===========================================================================
async def handle_index(request):
    return web.FileResponse(STATIC_INDEX, headers={"Cache-Control": "no-cache"})


async def handle_targets(request):
    is_admin, user_key = get_req_auth(request)
    browser_target = {"id": "browser", "name": "📱 Thiết bị này (Trình duyệt)", "kind": "browser"}
    if not is_admin:
        return web.json_response({
            "success": True,
            "is_admin": False,
            "is_ha_addon": IS_HA_ADDON,
            "user": user_key,
            "targets": [browser_target],
            "all_targets": [browser_target],
            "hidden_targets": [],
            "selected": "browser",
        })

    cfg = get_ha_cfg()
    all_targets = []
    if cfg["mpd_bt_host"]:
        all_targets.append({"id": "mpd_bt", "name": "🔵 Loa Bluetooth (MPD)", "kind": "mpd"})
    if cfg["mpd_35_host"]:
        all_targets.append({"id": "mpd_35", "name": "🔊 Loa 3.5mm (MPD)", "kind": "mpd"})
    if cfg["mpd_bt_host"] and cfg["mpd_35_host"]:
        all_targets.append({"id": "mpd_both", "name": "🎶 Cả 2 loa (BLE + 3.5mm)", "kind": "mpd_group"})
    all_targets.append(browser_target)

    global HA_BLE_ENTITY
    found_ha_ble = ""
    states = await ha_api("GET", "/states") or []
    for s in states:
        eid = s.get("entity_id", "")
        if eid.startswith("media_player.") and s.get("state") != "unavailable":
            fname = (s.get("attributes") or {}).get("friendly_name") or eid
            low_e = eid.lower()
            low_f = fname.lower()
            # Chỉ ẩn thực thể trùng khớp chính xác với loa MPD trực tiếp đã bật
            if cfg["mpd_35_host"] and any(k in low_e or k in low_f for k in ("loa_3_5", "loa 3.5", "3.5mm")):
                continue
            if cfg["mpd_bt_host"] and any(k in low_e or k in low_f for k in ("loa_ble", "loa ble", "bluetooth_audio")):
                continue
            if not cfg["mpd_bt_host"] and any(k in low_e or k in low_f for k in ("loa_ble", "loa ble", "bluetooth")):
                found_ha_ble = eid
            short_id = eid.replace("media_player.", "")
            icon = "🔵" if any(k in low_e or k in low_f for k in ("ble", "bluetooth")) else ("🔊" if any(k in low_e or k in low_f for k in ("loa", "speaker", "mpd", "audio")) else "📺")
            label = f"{icon} {fname} ({short_id})"
            all_targets.append({"id": f"ha:{eid}", "name": label, "kind": "ha"})
    HA_BLE_ENTITY = found_ha_ble
    if not cfg["mpd_bt_host"] and HA_BLE_ENTITY and cfg["mpd_35_host"]:
        all_targets.insert(1, {"id": "mpd_both", "name": "🎶 Cả 2 loa (BLE + 3.5mm)", "kind": "mpd_group"})

    hidden = set(STATE.get("hidden_targets") or [])
    visible = [t for t in all_targets if t["id"] not in hidden]
    if not visible:
        visible = [browser_target]
    selected = STATE.get("selected_target", "browser")
    if selected not in [t["id"] for t in visible]:
        selected = visible[0]["id"]
    return web.json_response({
        "success": True,
        "is_admin": True,
        "is_ha_addon": IS_HA_ADDON,
        "user": user_key,
        "targets": visible,
        "all_targets": all_targets,
        "hidden_targets": list(hidden),
        "selected": selected,
    })


async def handle_targets_visibility(request):
    is_admin, _ = get_req_auth(request)
    if not is_admin:
        return web.json_response({"success": False, "message": "Chỉ Admin mới được quản lý thiết bị phát!"}, status=403)
    body = await request.json()
    hidden = body.get("hidden_targets")
    if isinstance(hidden, list):
        STATE["hidden_targets"] = [str(x) for x in hidden]
        save_state()
    return web.json_response({"success": True, "hidden_targets": STATE.get("hidden_targets", [])})


async def handle_ha_config_get(request):
    is_admin, _ = get_req_auth(request)
    if not is_admin:
        return web.json_response({"success": False, "message": "Chỉ Admin mới xem được cấu hình HA!"}, status=403)
    cfg = get_ha_cfg()
    return web.json_response({
        "success": True,
        "is_ha_addon": IS_HA_ADDON,
        "url": cfg["url"],
        "has_token": bool(cfg["token"] or SUPERVISOR_TOKEN),
        "lan_ip": cfg["lan_ip"] or await detect_lan_ip(),
        "mpd_35_host": cfg["mpd_35_host"],
        "mpd_35_port": cfg["mpd_35_port"],
        "mpd_bt_host": cfg["mpd_bt_host"],
        "mpd_bt_port": cfg["mpd_bt_port"],
    })


async def handle_ha_config_post(request):
    is_admin, _ = get_req_auth(request)
    if not is_admin:
        return web.json_response({"success": False, "message": "Chỉ Admin mới sửa được cấu hình HA!"}, status=403)
    body = await request.json()
    prev = get_ha_cfg()
    new_url = str(body.get("url", prev["url"])).strip().rstrip("/")
    url_changed = (new_url != str(prev.get("url") or "").strip().rstrip("/"))
    tok_in = str(body["token"]).strip() if ("token" in body and str(body["token"]).strip() != "") else ""
    new_ha = {
        "url": new_url,
        "token": tok_in if tok_in else ("" if url_changed else prev["token"]),
        "lan_ip": str(body.get("lan_ip", prev["lan_ip"])).strip(),
        "mpd_35_host": str(body.get("mpd_35_host", prev["mpd_35_host"])).strip(),
        "mpd_35_port": int(body.get("mpd_35_port") or prev["mpd_35_port"] or 6600),
        "mpd_bt_host": str(body.get("mpd_bt_host", prev["mpd_bt_host"])).strip(),
        "mpd_bt_port": int(body.get("mpd_bt_port") or prev["mpd_bt_port"] or 6600),
    }
    if body.get("clear_token"):
        new_ha["token"] = ""
    STATE["ha"] = new_ha
    save_state()

    ha_msg = "Đã lưu cấu hình MPD/LAN."
    if new_ha["url"] and new_ha["token"]:
        states = await ha_api("GET", "/states", override_url=new_ha["url"], override_token=new_ha["token"])
        if isinstance(states, list):
            mps = [s for s in states if str(s.get("entity_id", "")).startswith("media_player.") and s.get("state") != "unavailable"]
            ha_msg = f"✅ Kết nối Home Assistant OK! Phát hiện {len(mps)} thiết bị loa/Tivi."
        else:
            return web.json_response({
                "success": False,
                "message": "❌ Đã lưu nhưng không kết nối được Home Assistant — kiểm tra lại URL hoặc Long-Lived Access Token!",
            }, status=400)
    return web.json_response({"success": True, "message": ha_msg})


async def handle_search(request):
    q = request.query.get("q", "").strip()
    limit = int(request.query.get("limit", "16") or 16)
    if not q:
        return web.json_response({"success": True, "items": []})
    try:
        items = await ytdlp_search(q, limit=limit)
        return web.json_response({"success": True, "items": items})
    except Exception as e:
        return web.json_response({"success": False, "message": str(e)}, status=500)


async def handle_feed(request):
    cat = request.query.get("cat", "trending").strip().lower()
    page = max(0, int(request.query.get("page", "0") or 0))
    seed = int(request.query.get("seed", "0") or 0)
    limit = max(8, min(24, int(request.query.get("limit", "12") or 12)))
    pool = FEED_CATEGORIES.get(cat, FEED_CATEGORIES["trending"])
    if isinstance(pool, str):
        pool = [pool]
    idx = (seed + page) % len(pool)
    q = pool[idx]
    # Add variety suffix after cycling through the whole pool once
    cycle = page // len(pool)
    if cycle > 0:
        suffixes = ["tuyển chọn", "mới", "hay", "live", "full"]
        q = f"{q} {suffixes[(cycle - 1) % len(suffixes)]}"
    try:
        items = list(await ytdlp_search(q, limit=limit))
        rng = random.Random(seed * 97 + page * 31 + idx)
        rng.shuffle(items)
        has_more = page < (len(pool) * 2 - 1)
        return web.json_response({"success": True, "cat": cat, "page": page, "has_more": has_more, "items": items})
    except Exception as e:
        return web.json_response({"success": False, "message": str(e)}, status=500)


async def handle_radio(request):
    return web.json_response({"success": True, "items": [{"type": "radio", **s} for s in RADIO_STATIONS]})


async def handle_state(request):
    is_admin, user_key = get_req_auth(request)
    bucket = get_user_bucket(is_admin, user_key)
    target = STATE.get("selected_target", "browser") if is_admin else "browser"
    mpd_info = {}
    if is_admin:
        mpd = get_mpd_endpoint("mpd_35" if target == "mpd_both" else target)
        if mpd:
            try:
                mpd_info = await mpd_command(mpd[0], mpd[1], ["status"])
            except Exception:
                mpd_info = {"state": "offline"}
        elif target.startswith("ha:"):
            mpd_info = await get_ha_player_status(target[3:])
    return web.json_response({
        "success": True,
        "is_admin": is_admin,
        "is_ha_addon": IS_HA_ADDON,
        "user": user_key,
        "selected_target": target,
        "current": bucket.get("current"),
        "current_index": -1,
        "queue": bucket.get("queue", []),
        "favorites": bucket.get("favorites", []),
        "sleep_until": bucket.get("sleep_until", 0),
        "mpd_state": mpd_info.get("state", ""),
        "elapsed": float(mpd_info.get("elapsed", 0) or 0),
        "volume": int(mpd_info.get("volume", 85)) if str(mpd_info.get("volume", "")).isdigit() else 85,
    })


async def handle_play(request):
    is_admin, user_key = get_req_auth(request)
    bucket = get_user_bucket(is_admin, user_key)
    body = await request.json()
    item = body.get("item")
    mode = body.get("mode", "now")
    target = (body.get("target") or STATE.get("selected_target", "browser")) if is_admin else "browser"
    if is_admin:
        STATE["selected_target"] = target
    if not item or not item.get("id"):
        return web.json_response({"success": False, "message": "Thiếu thông tin bài hát"}, status=400)
    if mode == "queue":
        bucket["queue"] = (bucket["queue"] + [item])[-200:]
        save_state()
        return web.json_response({"success": True, "message": "Đã thêm vào hàng chờ", "queue_len": len(bucket["queue"])})
    bucket["current"] = item
    save_state()
    if not is_admin or target == "browser":
        return web.json_response({"success": True, "browser": True, "current": item})
    try:
        res = await play_item_on_target(target, item, video=(mode == "video"))
        return web.json_response({"success": True, **res, "current": item})
    except Exception as e:
        return web.json_response({"success": False, "message": str(e)}, status=500)


async def handle_control(request):
    is_admin, user_key = get_req_auth(request)
    bucket = get_user_bucket(is_admin, user_key)
    body = await request.json()
    action = body.get("action", "")
    prev_target = STATE.get("selected_target", "browser") if is_admin else "browser"
    target = (body.get("target") or prev_target) if is_admin else "browser"
    if is_admin:
        STATE["selected_target"] = target
    try:
        if action == "select_target":
            if not is_admin:
                return web.json_response({"success": True})
            old_set = set(expand_targets(prev_target))
            new_set = set(expand_targets(target))
            for to_stop in (old_set - new_set):
                try:
                    await control_target(to_stop, "stop")
                except Exception:
                    pass
            save_state()
            return web.json_response({"success": True})
        if action == "next":
            if bucket["queue"]:
                nxt = bucket["queue"].pop(0)
                bucket["current"] = nxt
                save_state()
                if not is_admin or target == "browser":
                    return web.json_response({"success": True, "browser": True, "current": nxt})
                res = await play_item_on_target(target, nxt)
                return web.json_response({"success": True, **res, "current": nxt})
            return web.json_response({"success": False, "message": "Hàng chờ đang trống"})
        if action == "prev":
            if bucket.get("current"):
                if not is_admin or target == "browser":
                    return web.json_response({"success": True, "browser": True, "current": bucket["current"]})
                res = await play_item_on_target(target, bucket["current"])
                return web.json_response({"success": True, **res, "current": bucket["current"]})
            return web.json_response({"success": False, "message": "Chưa có bài đang phát"})
        if action == "play_index":
            try: idx = int(body.get("index", 0))
            except (TypeError, ValueError): idx = -1
            if 0 <= idx < len(bucket["queue"]):
                chosen = bucket["queue"].pop(idx)
                bucket["current"] = chosen
                save_state()
                if not is_admin or target == "browser":
                    return web.json_response({"success": True, "browser": True, "current": chosen})
                res = await play_item_on_target(target, chosen)
                return web.json_response({"success": True, **res, "current": chosen})
        if action == "remove_queue":
            try: idx = int(body.get("index", -1))
            except (TypeError, ValueError): idx = -1
            if 0 <= idx < len(bucket["queue"]):
                bucket["queue"].pop(idx)
                save_state()
            return web.json_response({"success": True})
        if action == "clear_queue":
            bucket["queue"] = []
            save_state()
            return web.json_response({"success": True})
        if action == "toggle_fav":
            item = body.get("item")
            if item and item.get("id"):
                favs = bucket["favorites"]
                exists = [f for f in favs if f.get("id") == item["id"]]
                if exists:
                    bucket["favorites"] = [f for f in favs if f.get("id") != item["id"]]
                else:
                    favs.insert(0, item)
                    del favs[200:]
                save_state()
            return web.json_response({"success": True, "favorites": bucket["favorites"]})
        if action == "sleep":
            try: mins = max(0, min(720, int(body.get("minutes", 0) or 0)))
            except (TypeError, ValueError): mins = 0
            bucket["sleep_until"] = (time.time() + mins * 60) if mins > 0 else 0
            save_state()
            return web.json_response({"success": True, "sleep_until": bucket["sleep_until"]})
        if is_admin and target != "browser":
            await control_target(target, action, volume=body.get("volume"), position=body.get("position"))
        return web.json_response({"success": True})
    except Exception as e:
        return web.json_response({"success": False, "message": str(e)}, status=500)


async def stream_ffmpeg_mp3(request, src_url, headers=None, probe_first=False):
    bitrate = str(OPTIONS.get("audio_bitrate") or "192k")
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error",
        "-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5",
        *_ffmpeg_header_args(headers),
        "-i", src_url, "-vn", "-c:a", "libmp3lame", "-b:a", bitrate, "-ar", "44100", "-ac", "2",
        "-f", "mp3", "pipe:1",
    ]
    if _client_disconnected(request):
        return web.Response(status=499)
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    first_chunk = b""
    if probe_first:
        try:
            first_chunk = await asyncio.wait_for(proc.stdout.read(16384), timeout=16)
        except asyncio.CancelledError:
            try: proc.kill(); await proc.wait()
            except Exception: pass
            raise
        except Exception:
            first_chunk = b""
        if not first_chunk:
            err = (await proc.stderr.read()).decode("utf-8", errors="ignore")[-220:]
            print(f"[TBV Media] MP3 ffmpeg empty: {err}", flush=True)
            try:
                proc.kill()
                await proc.wait()
            except Exception:
                pass
            return None

    resp = web.StreamResponse(status=200, headers={"Content-Type": "audio/mpeg", "Cache-Control": "no-store", **_video_cors_headers()})
    try:
        await resp.prepare(request)
        if first_chunk:
            await resp.write(first_chunk)
        while True:
            chunk = await proc.stdout.read(16384)
            if not chunk:
                break
            await resp.write(chunk)
    except (ConnectionError, ConnectionResetError, BrokenPipeError, asyncio.CancelledError):
        pass
    finally:
        try:
            proc.kill()
            await proc.wait()
        except Exception:
            pass
    return resp


async def _stream_audio_ytdlp_pipe(request, vid, with_clients=True):
    if _client_disconnected(request):
        return web.Response(status=499)
    bitrate = str(OPTIONS.get("audio_bitrate") or "192k")
    url_yt = f"https://www.youtube.com/watch?v={vid}"
    yt_cmd = _yt_dlp_base_args(with_clients=with_clients) + [
        "-f", "bestaudio[ext=m4a]/bestaudio/best", "-o", "-", url_yt
    ]
    ff_cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error",
        "-i", "pipe:0", "-vn", "-c:a", "libmp3lame", "-b:a", bitrate, "-ar", "44100", "-ac", "2",
        "-f", "mp3", "pipe:1"
    ]
    r_fd, w_fd = os.pipe()
    yt_proc = None
    ff_proc = None
    try:
        yt_proc = await asyncio.create_subprocess_exec(*yt_cmd, stdout=w_fd, stderr=asyncio.subprocess.DEVNULL)
        os.close(w_fd); w_fd = -1
        ff_proc = await asyncio.create_subprocess_exec(*ff_cmd, stdin=r_fd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        os.close(r_fd); r_fd = -1
    except Exception:
        if w_fd >= 0: os.close(w_fd)
        if r_fd >= 0: os.close(r_fd)
        for p in (yt_proc, ff_proc):
            if p and p.returncode is None:
                try: p.kill()
                except Exception: pass
        return None

    try:
        first_chunk = await asyncio.wait_for(ff_proc.stdout.read(16384), timeout=20)
    except asyncio.CancelledError:
        for p in (ff_proc, yt_proc):
            if p and p.returncode is None:
                try: p.kill(); await p.wait()
                except Exception: pass
        raise
    except Exception:
        first_chunk = b""
    if not first_chunk:
        for p in (yt_proc, ff_proc):
            if p and p.returncode is None:
                try: p.kill(); await p.wait()
                except Exception: pass
        return None

    resp = web.StreamResponse(status=200, headers={"Content-Type": "audio/mpeg", "Cache-Control": "no-store", **_video_cors_headers()})
    try:
        await resp.prepare(request)
        await resp.write(first_chunk)
        while True:
            chunk = await ff_proc.stdout.read(16384)
            if not chunk:
                break
            await resp.write(chunk)
    except (ConnectionError, ConnectionResetError, BrokenPipeError, asyncio.CancelledError):
        pass
    finally:
        for p in (ff_proc, yt_proc):
            if p and p.returncode is None:
                try: p.kill(); await p.wait()
                except Exception: pass
    return resp


_HTTP_SESSION = None
_PREFETCH_GEN = 0
_PREFETCH_QUEUE = []
_PREFETCH_EVENT = None
_PREFETCH_TASKS = []
_PREFETCH_STATUS = {}
_USER_ACTIVE_RESOLVES = 0
_USER_IDLE_EVENT = None
_STREAM_CACHE_TTL = 3600


def _get_http_session():
    global _HTTP_SESSION
    if _HTTP_SESSION is None or _HTTP_SESSION.closed:
        connector = TCPConnector(
            family=socket.AF_INET,
            limit=36,
            limit_per_host=12,
            ttl_dns_cache=300,
            keepalive_timeout=45,
        )
        _HTTP_SESSION = ClientSession(
            connector=connector,
            timeout=ClientTimeout(total=None, sock_connect=12, sock_read=60),
        )
    return _HTTP_SESSION


def _is_info_fresh(entry, ttl=_STREAM_CACHE_TTL):
    return bool(entry and (time.time() - entry[1] < ttl))


async def _probe_direct_url(url, headers=None, timeout_sec=5.0):
    if not url:
        return (False, 0, None)
    sess = _get_http_session()
    req_headers = dict(headers or {})
    req_headers["Range"] = "bytes=0-1"
    try:
        t = ClientTimeout(total=timeout_sec, sock_connect=min(4.0, timeout_sec), sock_read=timeout_sec)
        async with sess.get(url, headers=req_headers, timeout=t) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if resp.status in (200, 206) and not ctype.startswith(("text/", "application/vnd.apple.mpegurl", "application/x-mpegurl")):
                total_len = None
                cr = resp.headers.get("Content-Range", "")
                if "/" in cr:
                    tot = cr.rsplit("/", 1)[-1].strip()
                    if tot.isdigit():
                        total_len = tot
                elif resp.status == 200 and (resp.headers.get("Content-Length") or "").isdigit():
                    total_len = resp.headers.get("Content-Length")
                return (True, resp.status, total_len)
            return (False, resp.status, None)
    except Exception:
        return (False, 0, None)


async def _verify_info_streams(info, check_video=True):
    if not isinstance(info, dict):
        return False
    audio_ok = bool(info.get("verified_audio"))
    if not audio_ok:
        a_cands = list(info.get("dash_a_cands") or [])
        if not a_cands and info.get("dash_a"):
            a_cands = [{"url": info["dash_a"], "headers": info.get("dash_a_headers") or {}, "aac": bool(info.get("dash_a_aac")), "fid": ""}]
        for cand in a_cands[:4]:
            if not cand.get("aac"):
                continue
            ok, st, clen = await _probe_direct_url(cand.get("url"), cand.get("headers"), timeout_sec=4.5)
            if ok:
                info["verified_audio"] = {
                    "url": cand["url"],
                    "headers": cand.get("headers") or {},
                    "content_length": clen,
                    "fid": cand.get("fid", ""),
                }
                info["dash_a"] = cand["url"]
                info["dash_a_headers"] = cand.get("headers") or {}
                info["dash_a_aac"] = True
                audio_ok = True
                break

    if check_video and not info.get("verified_prog") and not info.get("prog_dead"):
        p_cands = list(info.get("prog_cands") or [])
        if not p_cands and info.get("prog"):
            p_cands = [info["prog"]]
        saw_prog_dead = False
        for pc in p_cands[:2]:
            ok, st, clen = await _probe_direct_url(pc.get("url"), pc.get("headers"), timeout_sec=4.0)
            if ok:
                info["verified_prog"] = {
                    "url": pc["url"],
                    "headers": pc.get("headers") or {},
                    "content_length": clen,
                    "fid": pc.get("fid", ""),
                }
                info["prog"] = pc
                saw_prog_dead = False
                break
            if st in (403, 410):
                saw_prog_dead = True
        if saw_prog_dead and not info.get("verified_prog"):
            info["prog_dead"] = True
    return audio_ok


_PREFETCH_INFLIGHT = {}


async def _resolve_and_verify_yt(vid, force_refresh=False, check_video=True, is_user=False):
    global _USER_ACTIVE_RESOLVES
    if is_user:
        _USER_ACTIVE_RESOLVES += 1
        if _USER_IDLE_EVENT is not None:
            _USER_IDLE_EVENT.clear()
        for _pv, _pt in list(_PREFETCH_INFLIGHT.items()):
            if _pv != vid and _pt and not _pt.done():
                _pt.cancel()
    try:
        cached = STREAM_CACHE.get(("vid_info", vid))
        if not force_refresh and _is_info_fresh(cached) and cached[0].get("verified_audio"):
            _PREFETCH_STATUS[vid] = {"state": "ready", "ts": time.time(), "audio_ok": True, "video_ok": bool(cached[0].get("verified_prog") or cached[0].get("dash_v") or cached[0].get("hls_v"))}
            return cached[0]

        profiles = ("default", "android_vr", "mweb")
        last_info = None
        for idx, prof in enumerate(profiles):
            try:
                info = await resolve_yt_video_info(
                    vid,
                    force_refresh=(force_refresh or idx > 0),
                    client_order=(prof,),
                )
            except Exception as e:
                if idx == len(profiles) - 1 and last_info is None:
                    raise e
                continue
            last_info = info
            if await _verify_info_streams(info, check_video=check_video):
                STREAM_CACHE[("vid_info", vid)] = (info, time.time())
                _PREFETCH_STATUS[vid] = {
                    "state": "ready",
                    "ts": time.time(),
                    "audio_ok": True,
                    "video_ok": bool(info.get("verified_prog") or info.get("dash_v") or info.get("hls_v")),
                }
                return info
            print(f"[TBV Media] Probe 403/fail ({vid}, profile={prof}), trying next client...", flush=True)

        if last_info is not None:
            STREAM_CACHE[("vid_info", vid)] = (last_info, time.time())
            _PREFETCH_STATUS[vid] = {
                "state": "fallback",
                "ts": time.time(),
                "audio_ok": False,
                "video_ok": bool(last_info.get("verified_prog") or last_info.get("dash_v") or last_info.get("hls_v")),
            }
            return last_info
        _PREFETCH_STATUS[vid] = {"state": "error", "ts": time.time(), "audio_ok": False, "video_ok": False}
        raise RuntimeError(f"Unable to resolve {vid}")
    except asyncio.CancelledError:
        raise
    except Exception:
        _PREFETCH_STATUS[vid] = {"state": "error", "ts": time.time(), "audio_ok": False, "video_ok": False}
        raise
    finally:
        if is_user:
            _USER_ACTIVE_RESOLVES = max(0, _USER_ACTIVE_RESOLVES - 1)
            if _USER_ACTIVE_RESOLVES == 0 and _USER_IDLE_EVENT is not None:
                _USER_IDLE_EVENT.set()


def _schedule_prefetch(vids, replace=True):
    global _PREFETCH_GEN
    clean = []
    seen = set()
    for v in (vids or []):
        sv = re.sub(r"[^A-Za-z0-9_-]", "", str(v or ""))
        if not sv or len(sv) < 6 or sv in seen:
            continue
        seen.add(sv)
        clean.append(sv)
        if len(clean) >= 16:
            break
    if not clean:
        return {}

    now = time.time()
    if replace:
        _PREFETCH_GEN += 1
        _PREFETCH_QUEUE.clear()
    gen = _PREFETCH_GEN
    existing_in_q = {v for _, v in _PREFETCH_QUEUE}
    statuses = {}
    for vid in clean:
        ce = STREAM_CACHE.get(("vid_info", vid))
        if _is_info_fresh(ce) and ce[0].get("verified_audio"):
            st = {"state": "ready", "ts": ce[1], "audio_ok": True, "video_ok": bool(ce[0].get("verified_prog") or ce[0].get("dash_v") or ce[0].get("hls_v"))}
            _PREFETCH_STATUS[vid] = st
            statuses[vid] = st["state"]
            continue
        cur_st = _PREFETCH_STATUS.get(vid)
        _ttl_st = 60 if (cur_st and cur_st.get("state") == "error") else 300
        if cur_st and cur_st.get("state") in ("ready", "fallback", "error") and (now - cur_st.get("ts", 0) < _ttl_st):
            statuses[vid] = cur_st["state"]
            continue
        if vid not in existing_in_q:
            _PREFETCH_QUEUE.append((gen, vid))
            existing_in_q.add(vid)
            if not (cur_st and cur_st.get("state") == "checking"):
                _PREFETCH_STATUS[vid] = {"state": "queued", "ts": now, "audio_ok": False, "video_ok": False}
        statuses[vid] = _PREFETCH_STATUS.get(vid, {}).get("state", "queued")

    if len(_PREFETCH_STATUS) > 500:
        oldest = sorted(_PREFETCH_STATUS.items(), key=lambda kv: kv[1].get("ts", 0))[:200]
        for k, _ in oldest:
            _PREFETCH_STATUS.pop(k, None)
    if _PREFETCH_EVENT is not None and _PREFETCH_QUEUE:
        _PREFETCH_EVENT.set()
    return statuses


async def _prefetch_worker_loop(worker_id):
    global _PREFETCH_EVENT, _USER_IDLE_EVENT
    while True:
        try:
            if not _PREFETCH_QUEUE:
                if _PREFETCH_EVENT is not None:
                    _PREFETCH_EVENT.clear()
                    await _PREFETCH_EVENT.wait()
                else:
                    await asyncio.sleep(0.5)
                continue
            if _USER_ACTIVE_RESOLVES > 0 and _USER_IDLE_EVENT is not None:
                await _USER_IDLE_EVENT.wait()
                continue
            gen, vid = _PREFETCH_QUEUE.pop(0)
            if gen != _PREFETCH_GEN:
                continue
            ce = STREAM_CACHE.get(("vid_info", vid))
            if _is_info_fresh(ce) and ce[0].get("verified_audio"):
                _PREFETCH_STATUS[vid] = {"state": "ready", "ts": time.time(), "audio_ok": True, "video_ok": True}
                continue
            _PREFETCH_STATUS[vid] = {"state": "checking", "ts": time.time(), "audio_ok": False, "video_ok": False}
            _pt = asyncio.create_task(_resolve_and_verify_yt(vid, force_refresh=False, check_video=True, is_user=False))
            _PREFETCH_INFLIGHT[vid] = _pt
            try:
                await _pt
            except asyncio.CancelledError:
                if not _pt.cancelled():
                    _pt.cancel()
                    raise
                if gen == _PREFETCH_GEN:
                    _PREFETCH_QUEUE.insert(0, (gen, vid))
                    _PREFETCH_STATUS[vid] = {"state": "queued", "ts": time.time(), "audio_ok": False, "video_ok": False}
            except Exception as e:
                print(f"[TBV Media] Prefetch[{worker_id}] fail ({vid}): {str(e)[:140]}", flush=True)
            finally:
                if _PREFETCH_INFLIGHT.get(vid) is _pt:
                    _PREFETCH_INFLIGHT.pop(vid, None)
            await asyncio.sleep(0.15)
        except asyncio.CancelledError:
            break
        except Exception:
            await asyncio.sleep(1.0)


async def handle_prefetch(request):
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"success": False, "message": "Invalid JSON"}, status=400)
    ids = body.get("ids") if isinstance(body, dict) else []
    replace = bool(body.get("replace", True)) if isinstance(body, dict) else True
    statuses = _schedule_prefetch(ids, replace=replace)
    return web.json_response({"success": True, "statuses": statuses})



def _history_file_for(is_admin, user_key):
    if is_admin: return HISTORY_FILE
    su = re.sub(r"[^a-z0-9_-]", "_", str(user_key or "guest").lower())[:40]
    return os.path.join(DATA_DIR, f"tbv_media_history_{su}.json")

def _save_history_items(items, hfile=HISTORY_FILE):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = hfile + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(items[:_HISTORY_MAX_ITEMS], f, ensure_ascii=False)
    os.chmod(tmp, 0o600)
    os.replace(tmp, hfile)

def _load_history_items(hfile=HISTORY_FILE):
    cutoff = time.time() - (_HISTORY_MAX_DAYS * 86400)
    raw = []
    if os.path.isfile(hfile):
        try:
            with open(hfile, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list): raw = data
        except Exception:
            raw = []
    cl = [x for x in raw if isinstance(x, dict) and float(x.get("played_at") or 0) >= cutoff]
    cl.sort(key=lambda x: float(x.get("played_at") or 0), reverse=True)
    cl = cl[:_HISTORY_MAX_ITEMS]
    if len(cl) != len(raw): _save_history_items(cl, hfile)
    return cl

async def handle_history_get(request):
    _adm, _uk = get_req_auth(request)
    _hf = _history_file_for(_adm, _uk)
    items = _load_history_items(_hf)
    now_vn = _dt.datetime.now(_VN_TZ)
    today_s = now_vn.strftime("%Y-%m-%d")
    min_s = (now_vn - _dt.timedelta(days=_HISTORY_MAX_DAYS - 1)).strftime("%Y-%m-%d")
    dc = {}
    for it in items:
        d = str(it.get("date_vn") or "")
        if d: dc[d] = dc.get(d, 0) + 1
    dates = [{"date": d, "count": c} for d, c in sorted(dc.items(), reverse=True)]
    rd = (request.query.get("date") or "all").strip()
    q = (request.query.get("q") or "").strip().lower()
    fl = items
    if rd and rd != "all": fl = [x for x in fl if x.get("date_vn") == rd]
    if q: fl = [x for x in fl if q in str(x.get("title") or "").lower() or q in str(x.get("channel") or "").lower()]
    return web.json_response({"success": True, "today": today_s, "min_date": min_s, "selected_date": rd, "total": len(items), "dates": dates, "items": fl[:400]})

async def handle_history_add(request):
    try: body = await request.json()
    except Exception: return web.json_response({"success": False}, status=400)
    it = body.get("item") if isinstance(body, dict) else None
    if not isinstance(it, dict) or not it.get("id"): return web.json_response({"success": False}, status=400)
    now = time.time()
    dt = _dt.datetime.fromtimestamp(now, _VN_TZ)
    dvn, tvn = dt.strftime("%Y-%m-%d"), dt.strftime("%H:%M")
    tp, iid = str(it.get("type") or "youtube")[:20], str(it.get("id"))[:300]
    e = {"id": iid, "type": tp, "title": str(it.get("title") or iid)[:240], "channel": str(it.get("channel") or "")[:160], "thumb": str(it.get("thumb") or "")[:500], "duration": str(it.get("duration") or "")[:32], "src": str(it.get("src") or "")[:80], "url": str(it.get("url") or "")[:800], "ua": str(it.get("ua") or "")[:240], "referer": str(it.get("referer") or "")[:400], "play_mode": "video" if body.get("play_mode") == "video" else "audio", "played_at": int(now), "date_vn": dvn, "time_vn": tvn}
    _adm, _uk = get_req_auth(request)
    _hf = _history_file_for(_adm, _uk)
    items = [x for x in _load_history_items(_hf) if not (x.get("id") == iid and x.get("type") == tp and x.get("date_vn") == dvn)]
    items.insert(0, e)
    _save_history_items(items, _hf)
    return web.json_response({"success": True, "entry": e})

async def handle_history_delete(request):
    try: body = await request.json()
    except Exception: return web.json_response({"success": False}, status=400)
    sc = (body.get("scope") or "item") if isinstance(body, dict) else "item"
    _adm, _uk = get_req_auth(request)
    _hf = _history_file_for(_adm, _uk)
    items = _load_history_items(_hf)
    if sc == "all": items = []
    elif sc == "date": items = [x for x in items if x.get("date_vn") != str(body.get("date") or "")]
    else:
        iid, tp, d = str(body.get("id") or ""), str(body.get("type") or ""), str(body.get("date") or "")
        items = [x for x in items if not (x.get("id") == iid and x.get("type") == tp and (not d or x.get("date_vn") == d))]
    _save_history_items(items, _hf)
    return web.json_response({"success": True, "remaining": len(items)})


async def handle_prefetch_status(request):
    raw_ids = request.query.get("ids", "")
    ids = [re.sub(r"[^A-Za-z0-9_-]", "", x) for x in raw_ids.split(",") if x.strip()][:40]
    out = {}
    for vid in ids:
        if not vid:
            continue
        ce = STREAM_CACHE.get(("vid_info", vid))
        if _is_info_fresh(ce) and ce[0].get("verified_audio"):
            out[vid] = "ready"
        else:
            st = _PREFETCH_STATUS.get(vid)
            out[vid] = st.get("state", "") if st else ""
    return web.json_response({"success": True, "statuses": out})


async def handle_stream_audio(request):
    raw_vid = request.match_info["vid"]
    want_m4a = raw_vid.lower().endswith(".m4a") or (request.query.get("client", "").strip().lower() == "browser")
    vid = re.sub(r"\.(mp3|m4a)$", "", raw_vid, flags=re.I)
    is_head = (request.method == "HEAD")

    _ce = STREAM_CACHE.get(("vid_info", vid))
    if not _is_valid_yt_vid(vid):
        return web.Response(status=400, text="Invalid YouTube video ID")
    was_cached = _is_info_fresh(_ce)
    cache_age = (time.time() - _ce[1]) if _ce else 9999.0
    try:
        info = await _resolve_and_verify_yt(vid, force_refresh=False, check_video=False, is_user=True)
    except Exception as e:
        print(f"[TBV Media] Audio resolve error ({vid}): {e}", flush=True)
        info = None

    if want_m4a and info:
        sess = _get_http_session()
        for attempt in range(2):
            if attempt > 0:
                try:
                    info = await _resolve_and_verify_yt(vid, force_refresh=True, check_video=False, is_user=True)
                except Exception:
                    break
            va = info.get("verified_audio") if info else None
            target_url = va["url"] if va else (info.get("dash_a") if (info and info.get("dash_a_aac")) else None)
            target_hdr = dict((va.get("headers") if va else info.get("dash_a_headers")) or {}) if info else {}
            if not target_url:
                break
            if is_head and va and va.get("content_length"):
                return web.Response(status=200, headers={
                    "Content-Type": "audio/mp4",
                    "Accept-Ranges": "bytes",
                    "Content-Length": str(va["content_length"]),
                    "Cache-Control": "no-store",
                    **_video_cors_headers(),
                })
            if is_head:
                target_hdr["Range"] = "bytes=0-0"
            elif "Range" in request.headers:
                target_hdr["Range"] = request.headers["Range"]
            try:
                async with sess.get(target_url, headers=target_hdr) as upstream:
                    ctype = (upstream.headers.get("Content-Type") or "audio/mp4").lower()
                    if upstream.status in (403, 410):
                        print(f"[TBV Media] Direct M4A rejected ({upstream.status}, {ctype}) for {vid} attempt={attempt}", flush=True)
                        if info:
                            info.pop("verified_audio", None)
                        if attempt == 0 and (was_cached or cache_age > 20):
                            continue
                        break
                    if upstream.status in (200, 206) and not ctype.startswith(("text/", "application/vnd.apple.mpegurl", "application/x-mpegurl")):
                        resp_headers = {
                            "Content-Type": "audio/mp4",
                            "Accept-Ranges": "bytes",
                            "Cache-Control": "no-store",
                            **_video_cors_headers(),
                        }
                        if is_head:
                            cr = upstream.headers.get("Content-Range", "")
                            if "/" in cr:
                                total = cr.rsplit("/", 1)[-1]
                                if total.isdigit():
                                    resp_headers["Content-Length"] = total
                            elif "Content-Length" in upstream.headers:
                                resp_headers["Content-Length"] = upstream.headers["Content-Length"]
                            return web.Response(status=200, headers=resp_headers)
                        for h in ("Content-Length", "Content-Range"):
                            if h in upstream.headers:
                                resp_headers[h] = upstream.headers[h]
                        resp = web.StreamResponse(status=upstream.status, headers=resp_headers)
                        try:
                            await resp.prepare(request)
                            async for chunk in upstream.content.iter_chunked(65536):
                                await resp.write(chunk)
                        except (ConnectionError, ConnectionResetError, BrokenPipeError, asyncio.CancelledError):
                            pass
                        return resp
                    print(f"[TBV Media] Direct M4A unexpected ({upstream.status}, {ctype}) for {vid}", flush=True)
                    break
            except Exception as e:
                print(f"[TBV Media] Direct M4A relay error ({vid}): {e}", flush=True)
                break

    if is_head:
        return web.Response(status=200, headers={"Content-Type": "audio/mp4" if want_m4a else "audio/mpeg", **_video_cors_headers()})

    if info:
        audio_cands = []
        if info.get("verified_audio"):
            audio_cands.append((info["verified_audio"]["url"], info["verified_audio"].get("headers")))
        if info.get("dash_a"):
            audio_cands.append((info["dash_a"], info.get("dash_a_headers")))
        if info.get("hls_a"):
            audio_cands.append((info["hls_a"], info.get("hls_a_headers")))
        if info.get("hls_muxed"):
            audio_cands.append((info["hls_muxed"], info.get("hls_muxed_headers")))
        if info.get("prog") and not info.get("prog_dead"):
            audio_cands.append((info["prog"]["url"], info["prog"].get("headers")))
        seen_u = set()
        dedup_cands = []
        for u, h in audio_cands:
            if u and u not in seen_u:
                seen_u.add(u)
                dedup_cands.append((u, h))
        for url_a, hdr_a in dedup_cands[:2]:
            if _client_disconnected(request):
                return web.Response(status=499)
            resp = await stream_ffmpeg_mp3(request, url_a, headers=hdr_a, probe_first=True)
            if resp is not None:
                return resp

    if _client_disconnected(request):
        return web.Response(status=499)
    for _wc in (False, True):
        if _client_disconnected(request):
            return web.Response(status=499)
        resp = await _stream_audio_ytdlp_pipe(request, vid, with_clients=_wc)
        if resp is not None:
            return resp
    if cache_age > 30:
        STREAM_CACHE.pop(("vid_info", vid), None)
    return web.Response(status=502, text="Audio stream failed")


def _client_disconnected(request):
    tr = getattr(request, "transport", None)
    return (tr is None) or tr.is_closing()


def _has_yt_cookies():
    cookies_path = os.path.join(DATA_DIR, "cookies.txt")
    return os.path.isfile(cookies_path) and os.path.getsize(cookies_path) > 0


def _yt_dlp_base_args(with_clients=True, player_client=None):
    args = ["yt-dlp", "--force-ipv4", "--no-playlist", "--no-progress", "--no-warnings"]
    cookies_path = os.path.join(DATA_DIR, "cookies.txt")
    has_cookies = _has_yt_cookies()
    if has_cookies and player_client != "android_vr":
        args += ["--cookies", cookies_path]
    if player_client == "android_vr":
        args += ["--extractor-args", "youtube:player_client=android_vr,tv_embedded"]
    elif player_client == "mweb":
        args += ["--extractor-args", "youtube:player_client=mweb,web"]
    elif player_client == "default":
        pass
    elif isinstance(player_client, str) and player_client:
        args += ["--extractor-args", f"youtube:player_client={player_client}"]
    elif with_clients:
        args += ["--extractor-args", "youtube:player_client=mweb,web"]
    pot_url = os.environ.get("BGUTIL_POT_URL", "http://127.0.0.1:4416").strip() or "http://127.0.0.1:4416"
    args += ["--extractor-args", f"youtubepot-bgutilhttp:base_url={pot_url}"]
    return args


def _ffmpeg_header_args(headers_dict):
    if not isinstance(headers_dict, dict):
        return []
    args = []
    ua = None
    lines = []
    for k, v in headers_dict.items():
        kl = str(k).lower()
        if kl in ("host", "accept-encoding", "range", "content-length"):
            continue
        if kl == "user-agent":
            ua = str(v)
        else:
            lines.append(f"{k}: {v}")
    if ua:
        args += ["-user_agent", ua]
    if lines:
        args += ["-headers", "\r\n".join(lines) + "\r\n"]
    return args


_RESOLVE_LOCKS = {}

async def resolve_yt_video_info(vid, force_refresh=False, client_order=None):
    if not _is_valid_yt_vid(vid):
        return {}
    if len(_RESOLVE_LOCKS) > 500:
        for _k in [k for k, v in _RESOLVE_LOCKS.items() if not v.locked()]:
            _RESOLVE_LOCKS.pop(_k, None)
    lock = _RESOLVE_LOCKS.setdefault(vid, asyncio.Lock())
    async with lock:
        return await _resolve_yt_video_info_impl(vid, force_refresh=force_refresh, client_order=client_order)

async def _resolve_yt_video_info_impl(vid, force_refresh=False, client_order=None):
    key = ("vid_info", vid)
    now = time.time()
    if not force_refresh:
        cached = STREAM_CACHE.get(key)
        if _is_info_fresh(cached):
            return cached[0]

    url_yt = f"https://www.youtube.com/watch?v={vid}"
    raw = None
    fallback_raw = None
    fallback_profile = "default"
    last_err = ""
    chosen_profile = "default"
    if client_order is None:
        order = ("default", "android_vr", "mweb")
    else:
        order = tuple(
            ("mweb" if x is True else ("default" if x is False else str(x)))
            for x in client_order
        )
    for prof in order:
        cmd = _yt_dlp_base_args(with_clients=(prof == "mweb"), player_client=prof) + ["-J", url_yt]
        proc = None
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            try:
                stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=25)
            except asyncio.CancelledError:
                try:
                    proc.kill()
                    await proc.wait()
                except Exception:
                    pass
                raise
            err_txt = stderr.decode("utf-8", errors="ignore").strip()
            out_txt = stdout.decode("utf-8", errors="ignore").strip()
            if out_txt:
                cand = json.loads(out_txt)
                if isinstance(cand, dict) and (cand.get("formats") or cand.get("url")):
                    warns = [ln.strip()[:180] for ln in err_txt.splitlines() if "WARNING:" in ln and "GVS PO Token" not in ln][:2]
                    for w in warns:
                        print(f"[TBV Media] yt-dlp {w}", flush=True)
                    fmts_cand = [f for f in (cand.get("formats") or []) if isinstance(f, dict) and str(f.get("url") or "").startswith("http")]
                    has_audio_only = any(str(f.get("vcodec") or "none").lower() == "none" and str(f.get("acodec") or "none").lower() != "none" for f in fmts_cand)
                    if not has_audio_only and len(order) > 1:
                        if fallback_raw is None:
                            fallback_raw = cand
                            fallback_profile = prof
                        continue
                    raw = cand
                    chosen_profile = prof
                    break
            err_lines = [ln.strip() for ln in err_txt.splitlines() if "ERROR:" in ln]
            err_msg = err_lines[-1][:400] if err_lines else (err_txt[-400:] or "empty json")
            last_err = f"rc={proc.returncode}: {err_msg}"
        except asyncio.CancelledError:
            if proc and proc.returncode is None:
                try: proc.kill(); await proc.wait()
                except Exception: pass
            raise
        except Exception as e:
            if proc and proc.returncode is None:
                try: proc.kill(); await proc.wait()
                except Exception: pass
            last_err = str(e)

    if not isinstance(raw, dict) and isinstance(fallback_raw, dict):
        raw = fallback_raw
        chosen_profile = fallback_profile
    if not isinstance(raw, dict):
        raise RuntimeError(f"yt-dlp failed ({last_err})")

    formats = [f for f in (raw.get("formats") or []) if isinstance(f, dict) and str(f.get("url") or "").startswith("http")]
    base_hdrs = raw.get("http_headers") if isinstance(raw.get("http_headers"), dict) else {}

    _top = raw if isinstance(raw, dict) else {}
    base_cookie = str((_top.get("cookies") if isinstance(_top, dict) else "") or "").strip()
    def clean_h(h, f_obj=None):
        d = {k: v for k, v in (h or base_hdrs).items() if k.lower() not in ("host", "accept-encoding", "range")}
        ck = str((f_obj or {}).get("cookies") or base_cookie or "").strip()
        if ck and not any(k.lower() == "cookie" for k in d):
            d["Cookie"] = ck
        d["Accept-Encoding"] = "identity"
        return d

    prog = []
    v_only = []
    a_only = []
    hls_muxed = []
    hls_v = []
    hls_a = []

    for f in formats:
        url = f.get("url") or ""
        proto = str(f.get("protocol") or "").lower()
        vc = str(f.get("vcodec") or "none").lower()
        ac = str(f.get("acodec") or "none").lower()
        h = int(f.get("height") or 0)
        fid = str(f.get("format_id") or "")
        is_hls = ("m3u8" in proto) or (".m3u8" in url) or ("manifest.googlevideo.com" in url)

        if not is_hls and proto in ("https", "http"):
            if vc != "none" and ac != "none" and f.get("ext") == "mp4":
                prog.append((1 if vc.startswith("avc1") else 0, 1 if h <= 720 else 0, h, f))
            elif vc != "none" and ac == "none" and h > 0 and h <= 1080:
                v_only.append((1 if vc.startswith("avc1") else 0, 1 if h <= 720 else 0, h, f))
            elif vc == "none" and ac != "none":
                is_aac = 1 if (ac.startswith("mp4a") or f.get("ext") == "m4a") else 0
                no_drc = 0 if "drc" in fid.lower() else 1
                no_sig = 0 if "&sig=" in url else 1
                a_only.append((is_aac, no_sig, no_drc, float(f.get("abr") or 0), f))
        elif is_hls:
            if vc != "none" and ac != "none" and h <= 1080:
                hls_muxed.append((1 if vc.startswith("avc1") else 0, 1 if h <= 720 else 0, h, f))
            elif vc != "none" and ac == "none" and h > 0 and h <= 1080:
                hls_v.append((1 if vc.startswith("avc1") else 0, 1 if h <= 720 else 0, h, f))
            elif vc == "none" and ac != "none":
                hls_a.append((1 if ac.startswith("mp4a") else 0, float(f.get("abr") or 0), f))

    prog.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
    v_only.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
    a_only.sort(key=lambda x: (x[0], x[1], x[2], x[3]), reverse=True)
    hls_muxed.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
    hls_v.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
    hls_a.sort(key=lambda x: (x[0], x[1]), reverse=True)

    best_v = v_only[0][3] if v_only else None
    best_a = a_only[0][4] if a_only else None
    best_hls_m = hls_muxed[0][3] if hls_muxed else None
    best_hls_v = hls_v[0][3] if hls_v else None
    best_hls_a = hls_a[0][2] if hls_a else None

    dash_a_cands = []
    seen_au = set()
    for _, _, _, _, fo in a_only:
        u = fo.get("url")
        if not u or u in seen_au:
            continue
        seen_au.add(u)
        dash_a_cands.append({
            "url": u,
            "headers": clean_h(fo.get("http_headers"), fo),
            "aac": str(fo.get("acodec") or "").lower().startswith("mp4a") or fo.get("ext") == "m4a",
            "fid": str(fo.get("format_id") or ""),
        })
        if len(dash_a_cands) >= 6:
            break

    prog_cands = [
        {"url": x[3]["url"], "headers": clean_h(x[3].get("http_headers"), x[3]), "fid": x[3].get("format_id", "")}
        for x in prog[:3]
    ]

    info = {
        "prog": prog_cands[0] if prog_cands else None,
        "prog_cands": prog_cands,
        "dash_v": best_v["url"] if best_v else None,
        "dash_v_headers": clean_h(best_v.get("http_headers"), best_v) if best_v else clean_h(base_hdrs),
        "dash_v_avc": str((best_v or {}).get("vcodec") or "").lower().startswith("avc1"),
        "dash_a": best_a["url"] if best_a else None,
        "dash_a_headers": clean_h(best_a.get("http_headers"), best_a) if best_a else clean_h(base_hdrs),
        "dash_a_aac": str((best_a or {}).get("acodec") or "").lower().startswith("mp4a"),
        "dash_a_cands": dash_a_cands,
        "hls_muxed": best_hls_m["url"] if best_hls_m else None,
        "hls_muxed_headers": clean_h(best_hls_m.get("http_headers"), best_hls_m) if best_hls_m else clean_h(base_hdrs),
        "hls_v": best_hls_v["url"] if best_hls_v else None,
        "hls_v_headers": clean_h(best_hls_v.get("http_headers"), best_hls_v) if best_hls_v else clean_h(base_hdrs),
        "hls_v_avc": str((best_hls_v or {}).get("vcodec") or "").lower().startswith("avc1"),
        "hls_a": best_hls_a["url"] if best_hls_a else None,
        "hls_a_headers": clean_h(best_hls_a.get("http_headers"), best_hls_a) if best_hls_a else clean_h(base_hdrs),
        "used_clients": (chosen_profile == "mweb"),
        "profile": chosen_profile,
    }
    print(f"[TBV Media] Video {vid} (client={chosen_profile}): prog={info['prog']['fid'] if info['prog'] else 'NONE'}, hls_muxed={bool(info['hls_muxed'])}, hls_va={bool(info['hls_v'] and (info['hls_a'] or info['dash_a']))}, dash={bool(info['dash_v'] and info['dash_a'])}, a_cands={len(dash_a_cands)}, total_fmts={len(formats)}", flush=True)
    if len(STREAM_CACHE) > 300:
        for _k, _ in sorted(STREAM_CACHE.items(), key=lambda kv: kv[1][1])[:100]:
            STREAM_CACHE.pop(_k, None)
    STREAM_CACHE[key] = (info, now)
    return info

def _video_cors_headers():
    return {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "GET, HEAD, OPTIONS",
        "Access-Control-Allow-Headers": "Range, Content-Type",
        "Access-Control-Expose-Headers": "Content-Length, Content-Range, Accept-Ranges",
    }

async def handle_stream_video_options(request):
    return web.Response(status=204, headers=_video_cors_headers())

def _has_vaapi_gpu():
    return os.path.exists("/dev/dri/renderD128") and os.access("/dev/dri/renderD128", os.R_OK | os.W_OK)

def _build_av_candidates(info, output_args, skip_prog=False):
    """Build ordered ffmpeg command candidates guaranteed to contain BOTH video AND audio tracks.
    Uses Intel VAAPI GPU (/dev/dri/renderD128) first when transcoding is needed, with automatic CPU fallback.
    """
    reconnect = ["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5", "-probesize", "1000000", "-analyzeduration", "1000000"]
    has_gpu = _has_vaapi_gpu()
    candidates = []

    def add_transcode_pair(base_label, input_args, map_args, is_avc, a_codec_args):
        if is_avc:
            candidates.append((base_label, [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                *input_args, *map_args, "-c:v", "copy", *a_codec_args, *output_args
            ]))
            return
        if has_gpu:
            candidates.append((f"{base_label}-vaapi", [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-vaapi_device", "/dev/dri/renderD128",
                *input_args, *map_args,
                "-vf", "format=nv12,hwupload", "-c:v", "h264_vaapi", "-qp", "24",
                *a_codec_args, *output_args
            ]))
        candidates.append((f"{base_label}-cpu", [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            *input_args, *map_args,
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "24", "-pix_fmt", "yuv420p",
            *a_codec_args, *output_args
        ]))

    # 1) HLS muxed (video + audio in one m3u8)
    if info.get("hls_muxed"):
        candidates.append(("hls-muxed", [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            *reconnect, *_ffmpeg_header_args(info.get("hls_muxed_headers")), "-i", info["hls_muxed"],
            "-map", "0:v:0", "-map", "0:a:0",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", *output_args
        ]))

    # 2) DASH video + DASH audio (prefer over HLS because HLS often returns 403)
    if info.get("dash_v") and info.get("dash_a"):
        in_args = [
            *reconnect, *_ffmpeg_header_args(info.get("dash_v_headers")), "-i", info["dash_v"],
            *reconnect, *_ffmpeg_header_args(info.get("dash_a_headers")), "-i", info["dash_a"],
        ]
        a_codec = ["-c:a", "copy"] if info.get("dash_a_aac") else ["-c:a", "aac", "-b:a", "128k"]
        add_transcode_pair("dash-va", in_args, ["-map", "0:v:0", "-map", "1:a:0"], bool(info.get("dash_v_avc")), a_codec)

    # 3) HLS video + HLS audio (or DASH audio) -> ALWAYS mux both tracks
    if info.get("hls_v") and (info.get("hls_a") or info.get("dash_a")):
        a_url = info.get("hls_a") or info.get("dash_a")
        a_hdr = info.get("hls_a_headers") if info.get("hls_a") else info.get("dash_a_headers")
        in_args = [
            *reconnect, *_ffmpeg_header_args(info.get("hls_v_headers")), "-i", info["hls_v"],
            *reconnect, *_ffmpeg_header_args(a_hdr), "-i", a_url,
        ]
        add_transcode_pair("hls-va", in_args, ["-map", "0:v:0", "-map", "1:a:0"], bool(info.get("hls_v_avc")), ["-c:a", "aac", "-b:a", "128k"])

    # 4) Progressive MP4 (already video + audio)
    if info.get("prog") and not skip_prog:
        candidates.append(("prog-mp4", [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            *reconnect, *_ffmpeg_header_args(info["prog"].get("headers")), "-i", info["prog"]["url"],
            "-map", "0:v:0", "-map", "0:a:0",
            "-c:v", "copy", "-c:a", "copy", *output_args
        ]))

    return candidates

async def _stream_video_ytdlp_pipe(request, vid, with_clients=False):
    if _client_disconnected(request):
        return web.Response(status=499)
    url_yt = f"https://www.youtube.com/watch?v={vid}"
    cmd = _yt_dlp_base_args(with_clients=with_clients) + [
        "-f", "18/22/best[ext=mp4][vcodec!=none][acodec!=none][height<=720]/best[vcodec!=none][acodec!=none]",
        "-o", "-", url_yt,
    ]
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
    )
    try:
        first_chunk = await asyncio.wait_for(proc.stdout.read(32768), timeout=20)
    except asyncio.CancelledError:
        try: proc.kill(); await proc.wait()
        except Exception: pass
        raise
    except Exception:
        first_chunk = b""
    if not first_chunk:
        try:
            proc.kill()
            await proc.wait()
        except Exception:
            pass
        print(f"[TBV Media] Video ytdlp-pipe failed ({vid}, wc={with_clients})", flush=True)
        return None
    headers = {"Content-Type": "video/mp4", "Cache-Control": "no-store", **_video_cors_headers()}
    resp = web.StreamResponse(status=200, headers=headers)
    try:
        if _client_disconnected(request):
            return web.Response(status=499)
        await resp.prepare(request)
        await resp.write(first_chunk)
        while True:
            chunk = await proc.stdout.read(65536)
            if not chunk:
                break
            await resp.write(chunk)
    except (ConnectionError, ConnectionResetError, BrokenPipeError, asyncio.CancelledError):
        pass
    finally:
        try:
            proc.kill()
            await proc.wait()
        except Exception:
            pass
    return resp

async def _stream_video_ffmpeg(request, info, vid, allow_retry=True, skip_prog=False):
    mp4_out = ["-movflags", "frag_keyframe+empty_moov+default_base_moof", "-f", "mp4", "pipe:1"]
    candidates = _build_av_candidates(info, mp4_out, skip_prog=skip_prog)
    saw_403 = bool(skip_prog)

    for label, cmd in candidates:
        if _client_disconnected(request):
            return web.Response(status=499)
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        try:
            first_chunk = await asyncio.wait_for(proc.stdout.read(32768), timeout=18)
        except asyncio.CancelledError:
            try: proc.kill(); await proc.wait()
            except Exception: pass
            raise
        except Exception:
            first_chunk = b""
        if first_chunk:
            headers = {"Content-Type": "video/mp4", "Cache-Control": "no-store", **_video_cors_headers()}
            resp = web.StreamResponse(status=200, headers=headers)
            try:
                if _client_disconnected(request):
                    return web.Response(status=499)
                await resp.prepare(request)
                await resp.write(first_chunk)
                while True:
                    chunk = await proc.stdout.read(65536)
                    if not chunk:
                        break
                    await resp.write(chunk)
            except (ConnectionError, ConnectionResetError, BrokenPipeError, asyncio.CancelledError):
                pass
            finally:
                try:
                    proc.kill()
                    await proc.wait()
                except Exception:
                    pass
            return resp
        try:
            proc.kill()
            await proc.wait()
        except Exception:
            pass
        try:
            err = (await asyncio.wait_for(proc.stderr.read(), timeout=2)).decode("utf-8", errors="ignore")[-260:]
        except Exception:
            err = "timeout reading stderr"
        print(f"[TBV Media] MP4 ffmpeg [{label}] failed ({vid}): {err}", flush=True)
        if "403" in err or "Forbidden" in err:
            saw_403 = True
            break

    if allow_retry and saw_403 and not _client_disconnected(request):
        STREAM_CACHE.pop(("vid_info", vid), None)
        alt_flag = not bool(info.get("used_clients"))
        try:
            alt_info = await resolve_yt_video_info(vid, force_refresh=True, client_order=(alt_flag,))
            return await _stream_video_ffmpeg(request, alt_info, vid, allow_retry=False)
        except Exception as e:
            print(f"[TBV Media] Retry client={alt_flag} failed ({vid}): {e}", flush=True)

    for _wc in (True, False):
        if _client_disconnected(request):
            return web.Response(status=499)
        pipe_resp = await _stream_video_ytdlp_pipe(request, vid, with_clients=_wc)
        if pipe_resp is not None:
            return pipe_resp
    STREAM_CACHE.pop(("vid_info", vid), None)
    return web.Response(status=502, text="All MP4 stream attempts failed")

async def handle_stream_video(request):
    vid = request.match_info["vid"].replace(".mp4", "")
    is_head = (request.method == "HEAD")
    _ce = STREAM_CACHE.get(("vid_info", vid))
    if not _is_valid_yt_vid(vid):
        return web.Response(status=400, text="Invalid YouTube video ID")
    was_cached = _is_info_fresh(_ce)
    try:
        info = await _resolve_and_verify_yt(vid, force_refresh=False, check_video=True, is_user=True)
    except Exception as e:
        print(f"[TBV Media] Video resolve error ({vid}): {e}", flush=True)
        if not is_head:
            pipe_resp = await _stream_video_ytdlp_pipe(request, vid)
            if pipe_resp is not None:
                return pipe_resp
        return web.Response(status=502, text=str(e))

    if _client_disconnected(request):
        return web.Response(status=499)

    # Tier 1: Direct progressive HTTPS MP4 with Range 206 (already video + audio)
    prog_failed = bool(info.get("prog_dead"))
    if info.get("prog") and not prog_failed:
        for attempt in range(2):
            if attempt > 0:
                try:
                    info = await resolve_yt_video_info(vid, force_refresh=True)
                except Exception:
                    break
            prog = info.get("prog")
            if not prog:
                break
            req_headers = dict(prog.get("headers") or {})
            if is_head:
                req_headers["Range"] = "bytes=0-0"
            elif "Range" in request.headers:
                req_headers["Range"] = request.headers["Range"]
            sess = _get_http_session()
            try:
                async with sess.get(prog["url"], headers=req_headers) as upstream:
                        ctype = (upstream.headers.get("Content-Type") or "video/mp4").lower()
                        if upstream.status in (403, 410) and attempt == 0 and was_cached:
                            STREAM_CACHE.pop(("vid_info", vid), None)
                            continue
                        if upstream.status in (200, 206) and not ctype.startswith(("text/", "application/vnd.apple.mpegurl", "application/x-mpegurl")):
                            resp_headers = {
                                "Content-Type": "video/mp4",
                                "Accept-Ranges": "bytes",
                                **_video_cors_headers(),
                            }
                            if is_head:
                                cr = upstream.headers.get("Content-Range", "")
                                if "/" in cr:
                                    total = cr.rsplit("/", 1)[-1]
                                    if total.isdigit():
                                        resp_headers["Content-Length"] = total
                                elif "Content-Length" in upstream.headers:
                                    resp_headers["Content-Length"] = upstream.headers["Content-Length"]
                                return web.Response(status=200, headers=resp_headers)
                            for h in ("Content-Length", "Content-Range"):
                                if h in upstream.headers:
                                    resp_headers[h] = upstream.headers[h]
                            resp = web.StreamResponse(status=upstream.status, headers=resp_headers)
                            try:
                                await resp.prepare(request)
                                async for chunk in upstream.content.iter_chunked(65536):
                                    await resp.write(chunk)
                            except (ConnectionError, ConnectionResetError, BrokenPipeError, asyncio.CancelledError):
                                pass
                            return resp
                        if upstream.status in (403, 410):
                            prog_failed = True
                            info["prog_dead"] = True
                        print(f"[TBV Media] Progressive MP4 rejected ({upstream.status}, {ctype}) for {vid}", flush=True)
                        break
            except Exception as e:
                print(f"[TBV Media] Progressive relay error ({vid}): {e}", flush=True)
                break

    if is_head:
        return web.Response(status=200, headers={"Content-Type": "video/mp4", **_video_cors_headers()})

    if _client_disconnected(request):
        return web.Response(status=499)
    return await _stream_video_ffmpeg(request, info, vid, skip_prog=prog_failed)


HLS_ROOT = os.environ.get("TBV_MEDIA_HLS_DIR", os.path.join(_CACHE_BASE, "hls"))
HLS_JOBS = {}  # safe_vid -> {"proc": Process, "yt_proc": Process|None, "dir": str, "ts": float}
_HLS_LOCKS = {}

async def _cleanup_old_hls(keep_vid=None, force=False):
    os.makedirs(HLS_ROOT, exist_ok=True)
    now = time.time()
    for k in list(HLS_JOBS.keys()):
        if k == keep_vid and not force:
            continue
        job = HLS_JOBS.get(k)
        if job and (force or (now - job.get("ts", 0) > 180)):
            for pk in ("proc", "yt_proc"):
                await _kill_wait(job.get(pk))
            HLS_JOBS.pop(k, None)
            try:
                shutil.rmtree(job["dir"], ignore_errors=True)
            except Exception:
                pass
    if len(HLS_JOBS) > 3:
        ordered = sorted(HLS_JOBS.items(), key=lambda kv: kv[1].get("ts", 0))
        for k, job in ordered[:-3]:
            if k == keep_vid and not force:
                continue
            for pk in ("proc", "yt_proc"):
                await _kill_wait(job.get(pk))
            HLS_JOBS.pop(k, None)
            try:
                shutil.rmtree(job["dir"], ignore_errors=True)
            except Exception:
                pass

async def _run_hls_attempt(
    cmd, m3u8_path, safe_vid, label,
    pipe_ytdlp_cmd=None, request=None,
    min_segs=1, wait_endlist_sec=0.0, feed_fn=None, out_meta=None
):
    async def _stop(p):
        if p is not None:
            try:
                if p.returncode is None:
                    p.kill()
                await asyncio.wait_for(p.wait(), timeout=2)
            except Exception:
                pass

    async def _cancel_feed(t):
        if t is not None and not t.done():
            t.cancel()
            try:
                await asyncio.wait_for(asyncio.gather(t, return_exceptions=True), timeout=2)
            except Exception:
                pass

    yt_proc = None
    feed_task = None
    feed_state = {"saw_403": False}
    if pipe_ytdlp_cmd:
        r_fd, w_fd = os.pipe()
        try:
            yt_proc = await asyncio.create_subprocess_exec(
                *pipe_ytdlp_cmd, stdout=w_fd, stderr=asyncio.subprocess.PIPE
            )
            os.close(w_fd); w_fd = -1
            proc = await asyncio.create_subprocess_exec(
                *cmd, stdin=r_fd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE
            )
            os.close(r_fd); r_fd = -1
        except Exception:
            if w_fd >= 0: os.close(w_fd)
            if r_fd >= 0: os.close(r_fd)
            await _stop(yt_proc)
            raise
    elif feed_fn is not None:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE
        )
        feed_task = feed_fn(proc, feed_state)
    else:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE
        )

    disconnected = False
    ready_since = None
    try:
        for _ in range(100):
            if request is not None and _client_disconnected(request):
                disconnected = True
                break
            seg_cnt = 0
            has_end = False
            if os.path.isfile(m3u8_path):
                try:
                    with open(m3u8_path, "r", encoding="utf-8", errors="ignore") as f:
                        mtxt = f.read()
                    seg_cnt = mtxt.count(".ts")
                    has_end = "#EXT-X-ENDLIST" in mtxt
                except Exception:
                    pass
            if (has_end and seg_cnt >= 1) or (proc.returncode == 0 and seg_cnt >= 1):
                if isinstance(out_meta, dict):
                    out_meta["feed_task"] = feed_task
                print(f"[TBV Media] HLS ready-vod ({label}, segs={seg_cnt}) for {safe_vid}", flush=True)
                return proc, yt_proc, False
            if seg_cnt >= max(1, int(min_segs)):
                if wait_endlist_sec <= 0:
                    if isinstance(out_meta, dict):
                        out_meta["feed_task"] = feed_task
                    print(f"[TBV Media] HLS ready ({label}, segs={seg_cnt}) for {safe_vid}", flush=True)
                    return proc, yt_proc, False
                now_m = time.monotonic()
                if ready_since is None:
                    ready_since = now_m
                elif (now_m - ready_since) >= wait_endlist_sec:
                    if isinstance(out_meta, dict):
                        out_meta["feed_task"] = feed_task
                    print(f"[TBV Media] HLS ready ({label}, segs={seg_cnt}) for {safe_vid}", flush=True)
                    return proc, yt_proc, False
            if proc.returncode is not None:
                await _cancel_feed(feed_task)
                try:
                    err = (await asyncio.wait_for(proc.stderr.read(), timeout=2)).decode("utf-8", errors="ignore")[-260:]
                except Exception:
                    err = ""
                yt_err = ""
                if yt_proc is not None:
                    await _stop(yt_proc)
                    try:
                        yt_err = (await asyncio.wait_for(yt_proc.stderr.read(), timeout=2)).decode("utf-8", errors="ignore").strip()[-260:]
                    except Exception:
                        yt_err = ""
                extra = f" | yt-dlp: {yt_err}" if yt_err else ""
                print(f"[TBV Media] HLS attempt [{label}] failed ({safe_vid}): {err}{extra}", flush=True)
                combined = err + " " + yt_err
                return None, None, (bool(feed_state.get("saw_403")) or "403" in combined or "Forbidden" in combined)
            await asyncio.sleep(0.15)
    except asyncio.CancelledError:
        await _cancel_feed(feed_task)
        await _stop(proc)
        await _stop(yt_proc)
        raise

    if not disconnected:
        print(f"[TBV Media] HLS attempt [{label}] timeout ({safe_vid})", flush=True)
    await _cancel_feed(feed_task)
    await _stop(proc)
    await _stop(yt_proc)
    return None, None, bool(feed_state.get("saw_403"))

async def ensure_hls_stream(vid, request=None):
    safe_vid = re.sub(r"[^A-Za-z0-9_-]", "", vid)
    if not safe_vid:
        raise RuntimeError("Invalid video id")
    if len(_HLS_LOCKS) > 200:
        for _k in [k for k, v in _HLS_LOCKS.items() if not v.locked()]:
            _HLS_LOCKS.pop(_k, None)
    lock = _HLS_LOCKS.setdefault(safe_vid, asyncio.Lock())
    async with lock:
        hls_dir = os.path.join(HLS_ROOT, safe_vid)
        m3u8_path = os.path.join(hls_dir, "index.m3u8")

        existing = HLS_JOBS.get(safe_vid)
        if existing and os.path.isfile(m3u8_path):
            existing["ts"] = time.time()
            return hls_dir, m3u8_path

        if request is not None and _client_disconnected(request):
            raise asyncio.CancelledError()
        info = await _resolve_and_verify_yt(vid, force_refresh=False, check_video=True, is_user=True)
        if request is not None and _client_disconnected(request):
            raise asyncio.CancelledError()

        await _cleanup_old_hls(keep_vid=safe_vid)
        shutil.rmtree(hls_dir, ignore_errors=True)
        os.makedirs(hls_dir, exist_ok=True)

        seg_pat = os.path.join(hls_dir, "seg_%04d.ts")
        hls_out = [
            "-f", "hls", "-hls_time", "3", "-hls_list_size", "0",
            "-hls_playlist_type", "event", "-hls_flags", "temp_file",
            "-hls_segment_filename", seg_pat, m3u8_path
        ]

        def _clear_dir():
            for fn in os.listdir(hls_dir):
                try: os.remove(os.path.join(hls_dir, fn))
                except Exception: pass

        async def _try_info(cur_info):
            skip_p = bool(cur_info.get("prog_dead"))
            got_403 = skip_p
            for lbl, cmd in _build_av_candidates(cur_info, hls_out, skip_prog=skip_p):
                if request is not None and _client_disconnected(request):
                    raise asyncio.CancelledError()
                _clear_dir()
                proc, yt_proc, s403 = await _run_hls_attempt(cmd, m3u8_path, safe_vid, lbl, request=request)
                if proc is not None:
                    return proc, yt_proc, False
                if s403:
                    got_403 = True
            return None, None, got_403

        proc, yt_proc, saw_403 = await _try_info(info)
        if proc is not None:
            HLS_JOBS[safe_vid] = {"proc": proc, "yt_proc": yt_proc, "dir": hls_dir, "ts": time.time()}
            return hls_dir, m3u8_path

        alt_flag = not bool(info.get("used_clients"))
        if saw_403 or not (info.get("dash_v") or info.get("hls_v") or info.get("hls_muxed")):
            if request is not None and _client_disconnected(request):
                raise asyncio.CancelledError()
            STREAM_CACHE.pop(("vid_info", vid), None)
            try:
                alt_info = await resolve_yt_video_info(vid, force_refresh=True, client_order=(alt_flag,))
                proc, yt_proc, _ = await _try_info(alt_info)
                if proc is not None:
                    HLS_JOBS[safe_vid] = {"proc": proc, "yt_proc": yt_proc, "dir": hls_dir, "ts": time.time()}
                    return hls_dir, m3u8_path
            except asyncio.CancelledError:
                raise
            except Exception as e:
                print(f"[TBV Media] HLS retry client={alt_flag} failed ({vid}): {e}", flush=True)

        # Ultimate fallback: yt-dlp pipe -> ffmpeg HLS (thu client con lai truoc)
        url_yt = f"https://www.youtube.com/watch?v={vid}"
        for _wc in (alt_flag, bool(info.get("used_clients"))):
            ctag = "mweb" if _wc else "def"
            yt_pipe_cmd = _yt_dlp_base_args(with_clients=_wc) + [
                "--no-progress",
                "-f", "18/22/best[ext=mp4][vcodec!=none][acodec!=none][height<=720]/best[vcodec!=none][acodec!=none]",
                "-o", "-", url_yt
            ]
            pipe_attempts = []
            if _has_vaapi_gpu():
                pipe_attempts.append((f"ytdlp-pipe-{ctag}-vaapi", [
                    "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                    "-vaapi_device", "/dev/dri/renderD128",
                    "-i", "pipe:0", "-vf", "format=nv12,hwupload", "-c:v", "h264_vaapi", "-qp", "24",
                    "-c:a", "aac", "-b:a", "128k", *hls_out
                ]))
            pipe_attempts.append((f"ytdlp-pipe-{ctag}-cpu", [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-i", "pipe:0", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "24", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "128k", *hls_out
            ]))
            for label, cmd in pipe_attempts:
                if request is not None and _client_disconnected(request):
                    raise asyncio.CancelledError()
                _clear_dir()
                proc, yt_proc, _ = await _run_hls_attempt(cmd, m3u8_path, safe_vid, label, pipe_ytdlp_cmd=yt_pipe_cmd, request=request)
                if proc is not None:
                    HLS_JOBS[safe_vid] = {"proc": proc, "yt_proc": yt_proc, "dir": hls_dir, "ts": time.time()}
                    return hls_dir, m3u8_path

        STREAM_CACHE.pop(("vid_info", vid), None)
        raise RuntimeError("All HLS attempts failed")


def _inject_hls_start_zero(body):
    if not body or "#EXT-X-START:" in body:
        return body
    lines = body.splitlines()
    out = []
    inserted = False
    for ln in lines:
        out.append(ln)
        if not inserted and ln.startswith("#EXT-X-PLAYLIST-TYPE:"):
            out.append("#EXT-X-START:TIME-OFFSET=0.0,PRECISE=YES")
            inserted = True
    if not inserted:
        new_out = []
        for ln in out:
            new_out.append(ln)
            if not inserted and ln.startswith("#EXTM3U"):
                new_out.append("#EXT-X-START:TIME-OFFSET=0.0,PRECISE=YES")
                inserted = True
        out = new_out
    return "\n".join(out) + ("\n" if body.endswith("\n") else "")


async def handle_stream_hls_m3u8(request):
    vid = request.match_info["vid"]
    if not _is_valid_yt_vid(vid):
        return web.Response(status=400, text="Invalid YouTube video ID")
    try:
        _, m3u8_path = await ensure_hls_stream(vid, request=request)
        with open(m3u8_path, "r", encoding="utf-8", errors="ignore") as f:
            body = _inject_hls_start_zero(f.read())
        return web.Response(
            text=body,
            headers={
                "Content-Type": "application/vnd.apple.mpegurl",
                "Cache-Control": "no-cache, no-store",
                **_video_cors_headers(),
            },
        )
    except asyncio.CancelledError:
        return web.Response(status=499)
    except Exception as e:
        print(f"[TBV Media] HLS m3u8 error ({vid}): {e}", flush=True)
        return web.Response(status=502, text=str(e))

async def handle_stream_hls_seg(request):
    safe_vid = re.sub(r"[^A-Za-z0-9_-]", "", request.match_info["vid"])
    seg = request.match_info["seg"]
    if not safe_vid or not re.fullmatch(r"seg_\d{4}\.ts", seg):
        return web.Response(status=400, text="Invalid segment")
    seg_path = os.path.join(HLS_ROOT, safe_vid, seg)
    if not os.path.isfile(seg_path):
        return web.Response(status=404, text="Segment not found")
    return web.FileResponse(
        seg_path,
        headers={
            "Content-Type": "video/mp2t",
            "Cache-Control": "public, max-age=3600",
            **_video_cors_headers(),
        },
    )


HLS_AUDIO_ROOT = os.environ.get("TBV_MEDIA_HLS_AUDIO_DIR", os.path.join(_CACHE_BASE, "hls_audio"))
HLS_AUDIO_JOBS = {}  # safe_vid -> {"proc": Process, "yt_proc": Process|None, "dir": str, "ts": float}
_HLS_AUDIO_LOCKS = {}


async def _reap_proc_bg(proc):
    if proc is None:
        return
    try:
        await proc.wait()
    except Exception:
        pass


async def _stop_audio_hls_job(job):
    if not job:
        return
    ft = job.get("feed_task")
    if ft is not None and not ft.done():
        ft.cancel()
        try:
            await asyncio.wait_for(asyncio.gather(ft, return_exceptions=True), timeout=2)
        except Exception:
            pass
    for pk in ("proc", "yt_proc"):
        await _kill_wait(job.get(pk))


async def _cleanup_old_hls_audio(keep_vid=None, force=False):
    os.makedirs(HLS_AUDIO_ROOT, exist_ok=True)
    now = time.time()
    for k in list(HLS_AUDIO_JOBS.keys()):
        if k == keep_vid and not force:
            continue
        job = HLS_AUDIO_JOBS.get(k)
        if job and (force or (now - job.get("ts", 0) > 180)):
            await _stop_audio_hls_job(job)
            HLS_AUDIO_JOBS.pop(k, None)
            try:
                shutil.rmtree(job["dir"], ignore_errors=True)
            except Exception:
                pass
    max_jobs = 2 if IS_HA_ADDON else 3
    if len(HLS_AUDIO_JOBS) > max_jobs:
        ordered = sorted(HLS_AUDIO_JOBS.items(), key=lambda kv: kv[1].get("ts", 0))
        for k, job in ordered[:-max_jobs]:
            if k == keep_vid and not force:
                continue
            await _stop_audio_hls_job(job)
            HLS_AUDIO_JOBS.pop(k, None)
            try:
                shutil.rmtree(job["dir"], ignore_errors=True)
            except Exception:
                pass


def _make_range_feed_fn(url, hdrs, total_hint=None):
    def _starter(proc, state):
        async def _feeder():
            sess = _get_http_session()
            chunk_size = 1572864  # 1.5 MB per Range chunk to bypass YouTube single-stream pacing
            offset = 0
            total_len = None
            if total_hint is not None and str(total_hint).isdigit():
                total_len = int(total_hint)
            base_hdr = {k: v for k, v in (hdrs or {}).items() if str(k).lower() not in ("range", "host")}
            t_req = ClientTimeout(total=35, sock_connect=10, sock_read=15)
            try:
                while proc.returncode is None and proc.stdin is not None and not proc.stdin.is_closing():
                    if total_len is not None and offset >= total_len:
                        break
                    end = (min(total_len - 1, offset + chunk_size - 1)) if total_len else (offset + chunk_size - 1)
                    req_hdr = dict(base_hdr)
                    req_hdr["Range"] = f"bytes={offset}-{end}"
                    chunk_ok = False
                    stop_all = False
                    for retry in range(3):
                        if proc.returncode is not None or proc.stdin is None or proc.stdin.is_closing():
                            stop_all = True
                            break
                        got = 0
                        try:
                            async with sess.get(url, headers=req_hdr, timeout=t_req) as resp:
                                if resp.status == 200 and offset > 0:
                                    stop_all = True
                                    break
                                if resp.status in (403, 410):
                                    state["saw_403"] = True
                                    stop_all = True
                                    break
                                if resp.status == 416:
                                    stop_all = True
                                    break
                                if resp.status not in (200, 206):
                                    if retry < 2:
                                        await asyncio.sleep(0.35)
                                        continue
                                    stop_all = True
                                    break
                                cr = resp.headers.get("Content-Range", "")
                                if "/" in cr:
                                    tot = cr.rsplit("/", 1)[-1].strip()
                                    if tot.isdigit():
                                        total_len = int(tot)
                                elif resp.status == 200 and (resp.headers.get("Content-Length") or "").isdigit():
                                    total_len = int(resp.headers["Content-Length"])
                                async for data in resp.content.iter_chunked(65536):
                                    if proc.returncode is not None or proc.stdin is None or proc.stdin.is_closing():
                                        stop_all = True
                                        break
                                    proc.stdin.write(data)
                                    await proc.stdin.drain()
                                    got += len(data)
                                offset += got
                                chunk_ok = True
                                if resp.status == 200 or got == 0 or (total_len is not None and offset >= total_len):
                                    stop_all = True
                                break
                        except (BrokenPipeError, ConnectionResetError):
                            stop_all = True
                            break
                        except asyncio.CancelledError:
                            raise
                        except Exception:
                            if got > 0:
                                offset += got
                                req_hdr["Range"] = f"bytes={offset}-{end}"
                            if retry < 2:
                                await asyncio.sleep(0.4)
                                continue
                            stop_all = True
                            break
                    if stop_all or not chunk_ok:
                        break
            except asyncio.CancelledError:
                raise
            finally:
                if proc.stdin is not None and not proc.stdin.is_closing():
                    try:
                        proc.stdin.close()
                    except Exception:
                        pass
        return asyncio.create_task(_feeder())
    return _starter


def _build_audio_hls_candidates(info, hls_out):
    reconnect = [
        "-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5",
        "-probesize", "500000", "-analyzeduration", "500000",
    ]
    candidates = []
    seen = set()

    def add_url(label, url, hdrs, can_copy=False, total_hint=None, allow_range_pipe=False):
        if not url or url in seen:
            return
        seen.add(url)
        hdr_args = _ffmpeg_header_args(hdrs)
        if allow_range_pipe and can_copy:
            candidates.append((
                f"{label}-range-copy",
                [
                    "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                    "-fflags", "+genpts",
                    "-probesize", "500000", "-analyzeduration", "500000",
                    "-i", "pipe:0",
                    "-vn", "-map", "0:a:0", "-c:a", "copy",
                    "-avoid_negative_ts", "make_zero",
                    *hls_out,
                ],
                _make_range_feed_fn(url, hdrs, total_hint=total_hint),
            ))
        if can_copy:
            candidates.append((
                f"{label}-copy",
                [
                    "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                    "-fflags", "+genpts",
                    *reconnect, *hdr_args, "-i", url,
                    "-vn", "-map", "0:a:0", "-c:a", "copy",
                    "-avoid_negative_ts", "make_zero",
                    *hls_out,
                ],
                None,
            ))
        candidates.append((
            f"{label}-aac",
            [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                *reconnect, *hdr_args, "-i", url,
                "-vn", "-map", "0:a:0", "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
                *hls_out,
            ],
            None,
        ))

    va = info.get("verified_audio")
    if va and va.get("url"):
        add_url("dash-va", va["url"], va.get("headers"), can_copy=True, total_hint=va.get("content_length"), allow_range_pipe=True)
    if info.get("dash_a"):
        add_url("dash-a", info["dash_a"], info.get("dash_a_headers"), can_copy=bool(info.get("dash_a_aac")), allow_range_pipe=bool(info.get("dash_a_aac")))
    if info.get("hls_a"):
        add_url("hls-a", info["hls_a"], info.get("hls_a_headers"), can_copy=False)
    if info.get("hls_muxed"):
        add_url("hls-muxed", info["hls_muxed"], info.get("hls_muxed_headers"), can_copy=False)
    if info.get("prog") and not info.get("prog_dead"):
        add_url("prog-mp4", info["prog"]["url"], info["prog"].get("headers"), can_copy=False)
    return candidates


async def ensure_hls_audio_stream(vid, request=None):
    safe_vid = re.sub(r"[^A-Za-z0-9_-]", "", vid)
    if not safe_vid:
        raise RuntimeError("Invalid video id")
    if len(_HLS_AUDIO_LOCKS) > 200:
        for _k in [k for k, v in _HLS_AUDIO_LOCKS.items() if not v.locked()]:
            _HLS_AUDIO_LOCKS.pop(_k, None)
    lock = _HLS_AUDIO_LOCKS.setdefault(safe_vid, asyncio.Lock())
    async with lock:
        hls_dir = os.path.join(HLS_AUDIO_ROOT, safe_vid)
        m3u8_path = os.path.join(hls_dir, "index.m3u8")

        existing = HLS_AUDIO_JOBS.get(safe_vid)
        if existing and os.path.isfile(m3u8_path):
            p = existing.get("proc")
            p_rc = p.returncode if p is not None else 0
            ended = False
            try:
                with open(m3u8_path, "r", encoding="utf-8", errors="ignore") as f:
                    ended = "#EXT-X-ENDLIST" in f.read()
            except Exception:
                ended = False
            if p_rc in (None, 0) or ended:
                existing["ts"] = time.time()
                return hls_dir, m3u8_path
            await _stop_audio_hls_job(existing)
            HLS_AUDIO_JOBS.pop(safe_vid, None)

        if request is not None and _client_disconnected(request):
            raise asyncio.CancelledError()
        info = await _resolve_and_verify_yt(vid, force_refresh=False, check_video=False, is_user=True)
        if request is not None and _client_disconnected(request):
            raise asyncio.CancelledError()

        await _cleanup_old_hls_audio(keep_vid=safe_vid)
        shutil.rmtree(hls_dir, ignore_errors=True)
        os.makedirs(hls_dir, exist_ok=True)

        seg_pat = os.path.join(hls_dir, "seg_%04d.ts")
        hls_out = [
            "-f", "hls", "-hls_time", "6", "-hls_list_size", "0",
            "-hls_playlist_type", "event", "-hls_flags", "temp_file",
            "-hls_segment_filename", seg_pat, m3u8_path,
        ]

        def _clear_dir():
            for fn in os.listdir(hls_dir):
                try:
                    os.remove(os.path.join(hls_dir, fn))
                except Exception:
                    pass

        def _register_job(proc, yt_proc, feed_task=None):
            asyncio.create_task(_reap_proc_bg(proc))
            if yt_proc is not None:
                asyncio.create_task(_reap_proc_bg(yt_proc))
            HLS_AUDIO_JOBS[safe_vid] = {
                "proc": proc,
                "yt_proc": yt_proc,
                "feed_task": feed_task,
                "dir": hls_dir,
                "ts": time.time(),
            }

        async def _try_info(cur_info):
            got_403 = False
            for lbl, cmd, feed_fn in _build_audio_hls_candidates(cur_info, hls_out):
                if request is not None and _client_disconnected(request):
                    raise asyncio.CancelledError()
                _clear_dir()
                meta = {}
                proc, yt_proc, s403 = await _run_hls_attempt(
                    cmd, m3u8_path, safe_vid, f"audio-{lbl}",
                    request=request, min_segs=2, wait_endlist_sec=0.8,
                    feed_fn=feed_fn, out_meta=meta
                )
                if proc is not None:
                    return proc, yt_proc, meta.get("feed_task"), False
                if s403:
                    got_403 = True
            return None, None, None, got_403

        proc, yt_proc, feed_task, saw_403 = await _try_info(info)
        if proc is not None:
            _register_job(proc, yt_proc, feed_task)
            return hls_dir, m3u8_path

        if saw_403:
            if request is not None and _client_disconnected(request):
                raise asyncio.CancelledError()
            STREAM_CACHE.pop(("vid_info", vid), None)
            try:
                alt_info = await _resolve_and_verify_yt(vid, force_refresh=True, check_video=False, is_user=True)
                proc, yt_proc, feed_task, _ = await _try_info(alt_info)
                if proc is not None:
                    _register_job(proc, yt_proc, feed_task)
                    return hls_dir, m3u8_path
            except asyncio.CancelledError:
                raise
            except Exception as e:
                print(f"[TBV Media] Audio HLS refresh failed ({vid}): {e}", flush=True)

        url_yt = f"https://www.youtube.com/watch?v={vid}"
        for _wc in (False, True):
            if request is not None and _client_disconnected(request):
                raise asyncio.CancelledError()
            ctag = "mweb" if _wc else "def"
            yt_pipe_cmd = _yt_dlp_base_args(with_clients=_wc) + [
                "-f", "bestaudio[ext=m4a]/bestaudio/best", "-o", "-", url_yt
            ]
            ff_cmd = [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-i", "pipe:0", "-vn", "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
                *hls_out,
            ]
            _clear_dir()
            proc, yt_proc, _ = await _run_hls_attempt(
                ff_cmd, m3u8_path, safe_vid, f"audio-pipe-{ctag}",
                pipe_ytdlp_cmd=yt_pipe_cmd, request=request, min_segs=2, wait_endlist_sec=0.8
            )
            if proc is not None:
                _register_job(proc, yt_proc)
                return hls_dir, m3u8_path

        STREAM_CACHE.pop(("vid_info", vid), None)
        raise RuntimeError("All Audio HLS attempts failed")


async def handle_stream_hls_audio_m3u8(request):
    vid = request.match_info["vid"]
    if not _is_valid_yt_vid(vid):
        return web.Response(status=400, text="Invalid YouTube video ID")
    try:
        _, m3u8_path = await ensure_hls_audio_stream(vid, request=request)
        with open(m3u8_path, "r", encoding="utf-8", errors="ignore") as f:
            body = _inject_hls_start_zero(f.read())
        return web.Response(
            text=body,
            headers={
                "Content-Type": "application/vnd.apple.mpegurl",
                "Cache-Control": "no-cache, no-store",
                **_video_cors_headers(),
            },
        )
    except asyncio.CancelledError:
        return web.Response(status=499)
    except Exception as e:
        print(f"[TBV Media] Audio HLS m3u8 error ({vid}): {e}", flush=True)
        return web.Response(status=502, text=str(e))


async def handle_stream_hls_audio_seg(request):
    safe_vid = re.sub(r"[^A-Za-z0-9_-]", "", request.match_info["vid"])
    seg = request.match_info["seg"]
    if not safe_vid or not re.fullmatch(r"seg_\d{4}\.ts", seg):
        return web.Response(status=400, text="Invalid segment")
    job = HLS_AUDIO_JOBS.get(safe_vid)
    if job:
        job["ts"] = time.time()
    seg_path = os.path.join(HLS_AUDIO_ROOT, safe_vid, seg)
    if not os.path.isfile(seg_path):
        return web.Response(status=404, text="Segment not found")
    return web.FileResponse(
        seg_path,
        headers={
            "Content-Type": "video/mp2t",
            "Cache-Control": "public, max-age=3600",
            **_video_cors_headers(),
        },
    )

async def handle_stream_radio(request):
    sid = request.match_info["sid"].replace(".mp3", "")
    st = next((x for x in RADIO_STATIONS if x["id"] == sid), None)
    if not st:
        return web.Response(status=404, text="Station not found")
    return await stream_ffmpeg_mp3(request, st["url"])



# ===========================================================================
# MULTI-SOURCE NAS API & STREAMING (Local Range 206 + SMB Concurrent Fix)
# ===========================================================================
async def handle_nas_sources_get(request):
    is_admin, _ = get_req_auth(request)
    srcs = get_nas_sources()
    if is_admin:
        items = [_public_nas_source(s) for s in srcs]
    else:
        items = [{"id": s.get("id"), "name": s.get("name") or s.get("id"), "kind": s.get("kind", "smb")} for s in srcs]
    return web.json_response({"success": True, "is_admin": is_admin, "sources": items})


async def handle_nas_sources_post(request):
    is_admin, _ = get_req_auth(request)
    if not is_admin:
        return web.json_response({"success": False, "message": "Chỉ Admin mới được thêm/sửa nguồn NAS!"}, status=403)
    body = await request.json()
    kind = str(body.get("kind") or "smb").strip().lower()
    src_id = str(body.get("id") or "").strip() or f"{kind}_{uuid.uuid4().hex[:6]}"
    name = str(body.get("name") or "").strip()

    srcs = get_nas_sources()
    existing = next((s for s in srcs if s.get("id") == src_id), None)

    if kind == "local":
        path = str(body.get("path") or "").strip()
        if not path:
            return web.json_response({"success": False, "message": "Chưa nhập đường dẫn thư mục cục bộ!"}, status=400)
        rp = os.path.realpath(path)
        allowed_roots = [os.path.realpath(r) for r in ("/mnt/Nas", "/media") if os.path.isdir(r)]
        if not any(rp == r or rp.startswith(r + os.sep) for r in allowed_roots):
            return web.json_response({"success": False, "message": "Chỉ cho phép thư mục trong /mnt/Nas hoặc /media!"}, status=403)
        path = rp
        new_src = {
            "id": src_id,
            "name": name or f"Thư mục ({path})",
            "kind": "local",
            "path": path,
        }
    else:
        host = str(body.get("host") or "").strip()
        share = str(body.get("share") or "").strip().strip("/\\")
        sub = str(body.get("subfolder") or "").strip().strip("/\\")
        user = str(body.get("user") or "").strip()
        pw = str(body.get("pass") or "")
        host_changed = existing and (existing.get("host") != host or existing.get("user") != user)
        if not pw and existing and existing.get("kind") == "smb" and not host_changed:
            pw = existing.get("pass", "")
        if not host or not share:
            return web.json_response({"success": False, "message": "Chưa nhập IP NAS hoặc tên Share!"}, status=400)
        new_src = {
            "id": src_id,
            "name": name or f"NAS ({host}/{share})",
            "kind": "smb",
            "host": host,
            "share": share,
            "subfolder": sub,
            "user": user,
            "pass": pw,
        }

    # Test connection before saving
    try:
        if new_src["kind"] == "smb":
            await asyncio.to_thread(_smb_register, new_src, False)
        data = await asyncio.to_thread(_nas_list_sync, new_src, "")
    except Exception as e:
        return web.json_response({"success": False, "message": f"❌ Chưa kết nối được nguồn NAS: {e}"}, status=400)

    if existing:
        existing.clear()
        existing.update(new_src)
    else:
        srcs.append(new_src)
    STATE["nas_sources"] = srcs
    save_state()
    return web.json_response({
        "success": True,
        "message": f"✅ Kết nối OK! Thấy {len(data['folders'])} thư mục, {len(data['tracks'])} nhạc, {len(data['videos'])} video.",
        "source": _public_nas_source(new_src),
        "sources": [_public_nas_source(s) for s in srcs],
        "data": data,
    })


async def handle_nas_sources_delete(request):
    is_admin, _ = get_req_auth(request)
    if not is_admin:
        return web.json_response({"success": False, "message": "Chỉ Admin mới được xóa nguồn NAS!"}, status=403)
    sid = request.match_info["sid"]
    srcs = [s for s in get_nas_sources() if s.get("id") != sid]
    STATE["nas_sources"] = srcs
    save_state()
    return web.json_response({"success": True, "sources": [_public_nas_source(s) for s in srcs]})



_PROBE_CACHE = {}

def _norm_vn(text):
    if not text:
        return ""
    s = unicodedata.normalize("NFD", str(text))
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return s.replace("đ", "d").replace("Đ", "D").lower().strip()


def _fmt_bitrate(bps):
    try:
        bps = int(bps or 0)
    except Exception:
        return ""
    if bps <= 0:
        return ""
    if bps >= 1_000_000:
        return f"{bps / 1_000_000:.1f} Mbps"
    return f"{round(bps / 1000)} kbps"


def _fmt_sample_rate(sr):
    try:
        sr = int(sr or 0)
    except Exception:
        return ""
    if sr <= 0:
        return ""
    khz = sr / 1000.0
    if abs(khz - round(khz)) < 0.05:
        return f"{int(round(khz))} kHz"
    return f"{khz:.1f} kHz"


def _extract_bit_depth_num(stream):
    codec = str(stream.get("codec_name") or "").lower()
    fmt = str(stream.get("sample_fmt") or "").lower()
    if codec.startswith("dsd"):
        return (1, "1-bit DSD")
    if "f64" in codec or fmt in ("dbl", "dblp"):
        return (64, "64-bit Float")
    if "f32" in codec or fmt in ("flt", "fltp"):
        return (32, "32-bit Float")
    for k in ("bits_per_raw_sample", "bits_per_sample"):
        try:
            v = int(stream.get(k) or 0)
            if v > 0:
                return (v, f"{v}-bit")
        except Exception:
            pass
    for tag, bits in (("pcm_s32", 32), ("s32", 32), ("pcm_s24", 24), ("s24", 24), ("pcm_s16", 16), ("s16", 16), ("u8", 8)):
        if tag in fmt or tag in codec:
            return (bits, f"{bits}-bit")
    return (0, "")


def _extract_bit_depth(stream):
    return _extract_bit_depth_num(stream)[1]


def _probe_local_sync(full_path, ext_hint=""):
    try:
        st = os.stat(full_path)
        cache_key = (full_path, int(st.st_mtime), int(st.st_size))
    except OSError:
        return None
    if cache_key in _PROBE_CACHE:
        return _PROBE_CACHE[cache_key]
    if len(_PROBE_CACHE) > 1500:
        _PROBE_CACHE.clear()
    try:
        out = subprocess.check_output(
            ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", full_path],
            timeout=5, stderr=subprocess.DEVNULL
        )
        meta = json.loads(out.decode("utf-8", errors="ignore"))
    except Exception:
        return None

    streams = meta.get("streams") or []
    fmt = meta.get("format") or {}
    is_audio_file = str(ext_hint or "").lower() in AUDIO_EXTS or full_path.lower().endswith(AUDIO_EXTS)
    v_stream = None if is_audio_file else next(
        (s for s in streams
         if s.get("codec_type") == "video"
         and not (s.get("disposition") or {}).get("attached_pic")
         and str(s.get("codec_name") or "").lower() not in ("mjpeg", "png", "bmp", "webp", "gif")),
        None
    )
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    dur = 0
    try:
        dur = int(float(fmt.get("duration") or 0))
    except Exception:
        pass

    parts = []
    codec_label = (ext_hint or "").upper().lstrip(".")
    if not codec_label and a_stream:
        codec_label = str(a_stream.get("codec_name") or "").upper()
    if v_stream:
        h = int(v_stream.get("height") or 0)
        res = "4K" if h >= 2100 else (f"{h}p" if h > 0 else "")
        vc = str(v_stream.get("codec_name") or "").upper()
        ac = str(a_stream.get("codec_name") or "").upper() if a_stream else ""
        br = _fmt_bitrate(fmt.get("bit_rate") or v_stream.get("bit_rate"))
        if codec_label:
            parts.append(codec_label)
        if res:
            parts.append(res)
        if vc:
            parts.append(f"{vc}/{ac}" if ac else vc)
        if br:
            parts.append(br)
    tier = ""
    badge = ""
    if v_stream:
        pass
    elif a_stream:
        raw_codec = str(a_stream.get("codec_name") or "").lower()
        sr_hz = 0
        try:
            sr_hz = int(float(a_stream.get("sample_rate") or 0))
        except Exception:
            sr_hz = 0
        bit_num, bits = _extract_bit_depth_num(a_stream)

        if raw_codec.startswith("dsd"):
            # ffprobe reports DSD byte-rate (352800 = DSD64, 705600 = DSD128, 1411200 = DSD256)
            dsd_name = "DSD256" if sr_hz >= 1400000 else ("DSD128" if sr_hz >= 700000 else "DSD64")
            codec_label = dsd_name
            tier, badge = "hires", f"HI-RES {dsd_name}"
        elif raw_codec in ("dts", "dca"):
            codec_label = "DTS"
            tier, badge = "dts", "DTS"
        else:
            if not codec_label:
                codec_label = raw_codec.upper() or "AUDIO"
            is_lossless_codec = (
                raw_codec.startswith("pcm_")
                or raw_codec in ("flac", "alac", "ape", "wavpack", "mlp", "truehd", "tta", "tak")
            )
            if is_lossless_codec and (bit_num >= 24 or sr_hz > 48000):
                tier = "hires"
                badge = f"HI-RES {bit_num}-BIT" if bit_num >= 24 else "HI-RES"
            elif is_lossless_codec:
                tier = "lossless"
                badge = "LOSSLESS"

        parts.append(codec_label)
        sr = "2.8 MHz" if (raw_codec.startswith("dsd") and sr_hz < 700000) else (
            "5.6 MHz" if (raw_codec.startswith("dsd") and sr_hz < 1400000) else (
                "11.2 MHz" if raw_codec.startswith("dsd") else _fmt_sample_rate(sr_hz)
            )
        )
        if bits and sr:
            parts.append(f"{bits} / {sr}")
        elif sr:
            parts.append(sr)
        elif bits:
            parts.append(bits)
        br = _fmt_bitrate(a_stream.get("bit_rate") or fmt.get("bit_rate"))
        if br:
            parts.append(br)
        ch = int(a_stream.get("channels") or 0)
        if ch == 2:
            parts.append("Stereo")
        elif ch == 1:
            parts.append("Mono")
        elif ch > 2:
            parts.append(f"{ch}ch")

    info = {
        "summary": " · ".join(parts),
        "duration": dur,
        "codec": codec_label,
        "tier": tier,
        "badge": badge,
    }
    _PROBE_CACHE[cache_key] = info
    return info


def _nas_search_sync(src, query, limit=120):
    q_norm = _norm_vn(query)
    if not q_norm:
        return {"folders": [], "tracks": [], "videos": [], "total": 0}
    terms = [t for t in q_norm.split() if t]
    src_id = src.get("id")
    src_label = src.get("name") or "NAS"
    kind = src.get("kind", "smb")
    folders, tracks, videos = [], [], []
    scanned = 0
    max_scan = 12000

    def match_name(text):
        n = _norm_vn(text)
        return all(t in n for t in terms)

    if kind == "local":
        base_dir = str(src.get("path") or "").strip()
        if not base_dir or not os.path.isdir(base_dir):
            raise RuntimeError(f"Thư mục cục bộ không tồn tại: {base_dir}")
        for root, dirs, files in os.walk(base_dir, followlinks=True):
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in ("@eaDir", "lost+found", "tbv_media", "tbv_drive_sync"))
            rel_dir = os.path.relpath(root, base_dir).replace("\\", "/")
            if rel_dir == ".":
                rel_dir = ""
            for d in dirs:
                scanned += 1
                child_rel = f"{rel_dir}/{d}" if rel_dir else d
                if match_name(d) or match_name(child_rel):
                    d_full = os.path.join(root, d)
                    has_cov = bool(_find_folder_cover_local(d_full, recurse_one=True))
                    folders.append({
                        "name": d,
                        "path": child_rel,
                        "sub": rel_dir or src_label,
                        "thumb": _nas_art_url(src_id, child_rel, "folder") if has_cov else "",
                    })
                if len(folders) + len(tracks) + len(videos) >= limit or scanned >= max_scan:
                    break
            for fn in sorted(files):
                if fn.startswith("."):
                    continue
                scanned += 1
                low = fn.lower()
                if not (low.endswith(AUDIO_EXTS) or low.endswith(VIDEO_EXTS)):
                    continue
                child_rel = f"{rel_dir}/{fn}" if rel_dir else fn
                stem = os.path.splitext(fn)[0]
                ext = os.path.splitext(fn)[1].upper().lstrip(".")
                if match_name(stem) or match_name(child_rel):
                    if low.endswith(AUDIO_EXTS):
                        tracks.append({
                            "type": "nas", "src": src_id, "media": "audio", "id": child_rel,
                            "title": stem, "channel": f"{src_label} • {ext}" + (f" • {rel_dir}" if rel_dir else ""),
                            "duration": 0, "thumb": _nas_art_url(src_id, child_rel),
                        })
                    else:
                        videos.append({
                            "type": "nas", "src": src_id, "media": "video", "id": child_rel,
                            "title": stem, "channel": f"Phim • {ext}" + (f" • {rel_dir}" if rel_dir else ""),
                            "duration": 0, "thumb": _nas_art_url(src_id, child_rel, "video"),
                        })
                if len(folders) + len(tracks) + len(videos) >= limit or scanned >= max_scan:
                    break
            if len(folders) + len(tracks) + len(videos) >= limit or scanned >= max_scan:
                break
    else:
        smbclient = _smb_register(src, reset=False)
        root_path, _ = _smb_safe_join(src, "")
        queue_dirs = [("", root_path, 0)]
        while queue_dirs and len(folders) + len(tracks) + len(videos) < limit and scanned < max_scan:
            rel_dir, cur_full, depth = queue_dirs.pop(0)
            try:
                entries = list(smbclient.scandir(cur_full))
            except Exception:
                continue
            for entry in entries:
                name = entry.name
                if name.startswith(".") or name in ("@eaDir", "lost+found"):
                    continue
                scanned += 1
                child_rel = f"{rel_dir}/{name}" if rel_dir else name
                if entry.is_dir():
                    if match_name(name) or match_name(child_rel):
                        folders.append({"name": name, "path": child_rel, "sub": rel_dir or src_label})
                    if depth < 5:
                        queue_dirs.append((child_rel, f"{cur_full}\\{name}", depth + 1))
                elif entry.is_file():
                    low = name.lower()
                    if not (low.endswith(AUDIO_EXTS) or low.endswith(VIDEO_EXTS)):
                        continue
                    stem = os.path.splitext(name)[0]
                    ext = os.path.splitext(name)[1].upper().lstrip(".")
                    if match_name(stem) or match_name(child_rel):
                        if low.endswith(AUDIO_EXTS):
                            tracks.append({
                                "type": "nas", "src": src_id, "media": "audio", "id": child_rel,
                                "title": stem, "channel": f"{src_label} • {ext}" + (f" • {rel_dir}" if rel_dir else ""),
                                "duration": 0, "thumb": "",
                            })
                        else:
                            videos.append({
                                "type": "nas", "src": src_id, "media": "video", "id": child_rel,
                                "title": stem, "channel": f"Phim • {ext}" + (f" • {rel_dir}" if rel_dir else ""),
                                "duration": 0, "thumb": "",
                            })
                if len(folders) + len(tracks) + len(videos) >= limit or scanned >= max_scan:
                    break

    return {
        "folders": folders[:40],
        "tracks": tracks[:limit],
        "videos": videos[:limit],
        "total": len(folders) + len(tracks) + len(videos),
    }


async def handle_nas_search(request):
    src_id = request.query.get("src", "").strip()
    q = request.query.get("q", "").strip()
    if not q:
        return web.json_response({"success": True, "folders": [], "tracks": [], "videos": [], "total": 0})
    src_obj = get_nas_source(src_id)
    if not src_obj:
        return web.json_response({"success": False, "message": "Chưa có nguồn NAS nào!"}, status=400)
    try:
        data = await asyncio.to_thread(_nas_search_sync, src_obj, q)
        return web.json_response({"success": True, **data})
    except Exception as e:
        return web.json_response({"success": False, "message": f"Lỗi tìm kiếm NAS: {e}"}, status=500)


async def handle_nas_probe(request):
    src_id = request.query.get("src", "").strip()
    rel = request.query.get("path", "").strip()
    if not rel:
        return web.json_response({"success": False}, status=400)
    src_obj = get_nas_source(src_id)
    if not src_obj:
        return web.json_response({"success": False}, status=404)
    ext = os.path.splitext(rel)[1]
    if ext.lower() not in (set(MEDIA_EXTS) | set(IMAGE_EXTS)):
        return web.json_response({"success": False}, status=404)
    if src_obj.get("kind") == "local":
        try:
            full_path, _ = _local_safe_join(src_obj["path"], rel)
            info = await asyncio.to_thread(_probe_local_sync, full_path, ext)
            if info:
                return web.json_response({"success": True, "info": info})
        except Exception:
            pass
    return web.json_response({"success": True, "info": {"summary": ext.upper().lstrip("."), "duration": 0, "codec": ext.upper().lstrip(".")}})

async def _build_art_cache(cache_file, cmd):
    tmp_file = cache_file + ".tmp.jpg"
    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, tmp_file,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL
        )
        await asyncio.wait_for(proc.wait(), timeout=8)
        if proc.returncode == 0 and os.path.isfile(tmp_file) and os.path.getsize(tmp_file) > 200:
            os.replace(tmp_file, cache_file)
            _prune_art_cache(max_files=500)
            return True
    except Exception:
        pass
    finally:
        await _kill_wait(proc)
    try:
        if os.path.exists(tmp_file):
            os.remove(tmp_file)
    except OSError:
        pass
    return False


async def handle_nas_art(request):
    src_id = request.query.get("src", "").strip()
    rel = request.query.get("path", "").strip()
    kind = request.query.get("kind", "").strip().lower()
    if not rel:
        return web.Response(status=404)
    src_obj = get_nas_source(src_id)
    if not src_obj or src_obj.get("kind") != "local":
        return web.Response(status=404)
    try:
        full_path, _ = _local_safe_join(src_obj["path"], rel)
    except Exception:
        return web.Response(status=400)
    if not os.path.exists(full_path):
        return web.Response(status=404)

    os.makedirs(_ART_CACHE_DIR, exist_ok=True)
    try:
        st = os.stat(full_path)
        sig = f"{kind}|{full_path}|{int(st.st_mtime)}|{st.st_size}"
    except OSError:
        return web.Response(status=404)

    now = time.time()
    miss_ts = _ART_MISS_CACHE.get(sig)
    if miss_ts and (now - miss_ts < 600):
        return web.Response(status=404)

    h = hashlib.md5(sig.encode("utf-8")).hexdigest()
    cache_file = os.path.join(_ART_CACHE_DIR, f"{h}.jpg")
    art_headers = {"Cache-Control": "public, max-age=86400", "Content-Type": "image/jpeg"}

    if os.path.isfile(cache_file) and os.path.getsize(cache_file) > 200:
        return web.FileResponse(cache_file, headers=art_headers)

    lock = _ART_LOCKS.setdefault(h, asyncio.Lock())
    async with lock:
        if os.path.isfile(cache_file) and os.path.getsize(cache_file) > 200:
            return web.FileResponse(cache_file, headers=art_headers)

        # Case 1: Folder cover
        if kind == "folder" or os.path.isdir(full_path):
            cover = await asyncio.to_thread(_find_folder_cover_local, full_path, True)
            if not cover:
                _ART_MISS_CACHE[sig] = now
                return web.Response(status=404)
            ok = await _build_art_cache(
                cache_file,
                ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", cover,
                 "-vf", "scale='min(480,iw)':-2", "-frames:v", "1", "-q:v", "4"]
            )
            if ok:
                return web.FileResponse(cache_file, headers=art_headers)
            ctype = mimetypes.guess_type(cover)[0] or "image/jpeg"
            return web.FileResponse(cover, headers={"Cache-Control": "public, max-age=86400", "Content-Type": ctype})

        if os.path.splitext(full_path)[1].lower() not in (set(MEDIA_EXTS) | set(IMAGE_EXTS)):
            return web.Response(status=404)
        # Case 2: Video thumbnail (same-name poster -> folder cover -> frame at 5s)
        if kind == "video" or full_path.lower().endswith(VIDEO_EXTS):
            stem_base = os.path.splitext(full_path)[0]
            poster = next((stem_base + e for e in IMAGE_EXTS if os.path.isfile(stem_base + e)), None)
            if poster:
                ok = await _build_art_cache(
                    cache_file,
                    ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", poster,
                     "-vf", "scale='min(480,iw)':-2", "-frames:v", "1", "-q:v", "4"]
                )
                if ok:
                    return web.FileResponse(cache_file, headers=art_headers)
            ok = await _build_art_cache(
                cache_file,
                ["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", "5", "-i", full_path,
                 "-vf", "scale='min(480,iw)':-2", "-frames:v", "1", "-q:v", "5"]
            )
            if ok:
                return web.FileResponse(cache_file, headers=art_headers)
            _ART_MISS_CACHE[sig] = now
            return web.Response(status=404)

        # Case 3: Audio embedded cover art -> fallback to folder cover image
        ok = await _build_art_cache(
            cache_file,
            ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", full_path,
             "-an", "-vcodec", "mjpeg", "-vf", "scale='min(480,iw)':-2", "-frames:v", "1", "-q:v", "4"]
        )
        if ok:
            return web.FileResponse(cache_file, headers=art_headers)

        folder_cover = await asyncio.to_thread(_find_folder_cover_local, os.path.dirname(full_path), False)
        if folder_cover:
            ok2 = await _build_art_cache(
                cache_file,
                ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", folder_cover,
                 "-vf", "scale='min(480,iw)':-2", "-frames:v", "1", "-q:v", "4"]
            )
            if ok2:
                return web.FileResponse(cache_file, headers=art_headers)
            ctype = mimetypes.guess_type(folder_cover)[0] or "image/jpeg"
            return web.FileResponse(folder_cover, headers={"Cache-Control": "public, max-age=86400", "Content-Type": ctype})

        _ART_MISS_CACHE[sig] = now
        return web.Response(status=404)


async def handle_nas_list(request):
    src_id = request.query.get("src", "").strip()
    rel = request.query.get("path", "")
    src = get_nas_source(src_id)
    if not src:
        return web.json_response({
            "success": False,
            "message": "Chưa có nguồn NAS nào. Vào mục ⚙️ Cài đặt để thêm thư mục cục bộ hoặc NAS SMB!",
        }, status=400)
    try:
        data = await asyncio.to_thread(_nas_list_sync, src, rel)
        return web.json_response({"success": True, **data})
    except Exception as e:
        return web.json_response({"success": False, "message": f"Không mở được thư mục NAS: {e}"}, status=500)


async def handle_nas_play_folder(request):
    is_admin, user_key = get_req_auth(request)
    bucket = get_user_bucket(is_admin, user_key)
    body = await request.json()
    src_id = str(body.get("src") or "").strip()
    rel = body.get("path", "")
    target = (body.get("target") or STATE.get("selected_target", "browser")) if is_admin else "browser"
    if is_admin:
        STATE["selected_target"] = target
    src = get_nas_source(src_id)
    if not src:
        return web.json_response({"success": False, "message": "Chưa cấu hình nguồn NAS!"}, status=400)
    try:
        data = await asyncio.to_thread(_nas_list_sync, src, rel)
        tracks = data.get("tracks") or []
        if not tracks:
            return web.json_response({"success": False, "message": "Thư mục này chưa có file nhạc nào!"}, status=400)
        bucket["current"] = tracks[0]
        bucket["queue"] = list(tracks[1:201])
        save_state()
        if not is_admin or target == "browser":
            return web.json_response({"success": True, "browser": True, "count": len(tracks), "current": tracks[0]})
        res = await play_item_on_target(target, tracks[0], video=False)
        return web.json_response({"success": True, **res, "count": len(tracks), "current": tracks[0]})
    except Exception as e:
        return web.json_response({"success": False, "message": str(e)}, status=500)


async def _stream_local_range(request, full_path, default_mime):
    """Stream local file with full HTTP 206 Range support (instant seek on browser/TV)."""
    if not os.path.isfile(full_path):
        return web.Response(status=404, text="File not found")
    size = os.path.getsize(full_path)
    ctype = mimetypes.guess_type(full_path)[0] or default_mime
    rng = request.headers.get("Range", "")
    start, end = 0, size - 1
    status = 200
    headers = {
        "Content-Type": ctype,
        "Accept-Ranges": "bytes",
        "Cache-Control": "no-store",
        **_video_cors_headers(),
    }
    if rng.startswith("bytes="):
        m = re.match(r"bytes=(\d*)-(\d*)", rng)
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start = int(m.group(1))
                end = min(int(m.group(2)), size - 1) if m.group(2) else (size - 1)
            else:
                suffix = int(m.group(2))
                if suffix <= 0:
                    return web.Response(status=416, headers={"Content-Range": f"bytes */{size}"})
                start = max(0, size - suffix)
                end = size - 1
            if size <= 0 or start < 0 or start >= size or start > end:
                return web.Response(status=416, headers={"Content-Range": f"bytes */{size}"})
            status = 206
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    length = end - start + 1
    headers["Content-Length"] = str(length)
    if request.method == "HEAD":
        return web.Response(status=status, headers=headers)
    resp = web.StreamResponse(status=status, headers=headers)
    await resp.prepare(request)
    try:
        with open(full_path, "rb") as f:
            f.seek(start)
            rem = length
            while rem > 0:
                chunk = await asyncio.to_thread(f.read, min(65536, rem))
                if not chunk:
                    break
                await resp.write(chunk)
                rem -= len(chunk)
    except (ConnectionError, ConnectionResetError, BrokenPipeError, asyncio.CancelledError):
        pass
    return resp


_TRANSCODE_CACHE_DIR = os.environ.get("TBV_MEDIA_CACHE_DIR", os.path.join(_CACHE_BASE, "transcode"))
_TRANSCODE_LOCKS = {}
_CODEC_CACHE = {}

def _probe_stream_codec(full_path):
    st = os.stat(full_path)
    key = (full_path, st.st_size, int(st.st_mtime))
    if key in _CODEC_CACHE:
        return _CODEC_CACHE[key]
    if len(_CODEC_CACHE) > 2000:
        _CODEC_CACHE.clear()
    out = subprocess.check_output(
        ["ffprobe", "-v", "quiet", "-select_streams", "a:0",
         "-show_entries", "stream=codec_name,channels,sample_rate,sample_fmt,bits_per_raw_sample,bits_per_sample", "-of", "json", full_path],
        timeout=5, stderr=subprocess.DEVNULL
    )
    data = json.loads(out.decode("utf-8", errors="ignore") or "{}")
    st0 = (data.get("streams") or [{}])[0]
    bit_num, _ = _extract_bit_depth_num(st0)
    try:
        sr_hz = int(float(st0.get("sample_rate") or 0))
    except Exception:
        sr_hz = 0
    res = {
        "codec": str(st0.get("codec_name") or "").lower(),
        "channels": int(st0.get("channels") or 0),
        "bits": bit_num,
        "sample_rate": sr_hz,
    }
    _CODEC_CACHE[key] = res
    return res

def _prune_transcode_cache(max_files=6):
    try:
        if not os.path.isdir(_TRANSCODE_CACHE_DIR):
            return
        files = []
        for fn in os.listdir(_TRANSCODE_CACHE_DIR):
            fp = os.path.join(_TRANSCODE_CACHE_DIR, fn)
            if os.path.isfile(fp) and not fn.endswith(".tmp"):
                try:
                    files.append((os.path.getmtime(fp), fp))
                except OSError:
                    pass
        files.sort(reverse=True)
        for _, fp in files[max_files:]:
            try:
                os.remove(fp)
            except OSError:
                pass
    except Exception:
        pass

async def _get_or_transcode_cached(full_path, out_fmt="wav"):
    os.makedirs(_TRANSCODE_CACHE_DIR, exist_ok=True)
    st = os.stat(full_path)
    h = hashlib.md5(f"{full_path}|{st.st_size}|{int(st.st_mtime)}|{out_fmt}".encode("utf-8")).hexdigest()
    ext = out_fmt if out_fmt in ("wav", "flac", "mp3") else "wav"
    final_path = os.path.join(_TRANSCODE_CACHE_DIR, f"{h}.{ext}")
    if os.path.isfile(final_path) and os.path.getsize(final_path) > 1024:
        try:
            os.utime(final_path, None)
        except OSError:
            pass
        return final_path

    lock = _TRANSCODE_LOCKS.setdefault(h, asyncio.Lock())
    async with lock:
        if os.path.isfile(final_path) and os.path.getsize(final_path) > 1024:
            return final_path
        tmp_path = final_path + ".tmp"
        if ext == "wav":
            s_info = {}
            try:
                s_info = await asyncio.to_thread(_probe_stream_codec, full_path)
            except Exception:
                s_info = {}
            s_codec = s_info.get("codec", "")
            s_bits = int(s_info.get("bits") or 0)
            s_sr = int(s_info.get("sample_rate") or 0)
            if s_codec.startswith("dsd"):
                # Decode DSD to Hi-Res 24-bit / 88.2 kHz PCM WAV
                cmd = [
                    "ffmpeg", "-nostdin", "-y", "-i", full_path, "-vn",
                    "-ac", "2", "-ar", "88200", "-c:a", "pcm_s24le", "-f", "wav", tmp_path
                ]
            elif s_bits >= 24 or s_sr > 48000:
                # Preserve Hi-Res 24-bit PCM WAV (keeps original sample rate)
                cmd = [
                    "ffmpeg", "-nostdin", "-y", "-i", full_path, "-vn",
                    "-ac", "2", "-c:a", "pcm_s24le", "-f", "wav", tmp_path
                ]
            else:
                cmd = [
                    "ffmpeg", "-nostdin", "-y", "-i", full_path, "-vn",
                    "-ac", "2", "-c:a", "pcm_s16le", "-f", "wav", tmp_path
                ]
        elif ext == "flac":
            cmd = [
                "ffmpeg", "-nostdin", "-y", "-i", full_path, "-vn",
                "-ac", "2", "-c:a", "flac", "-f", "flac", tmp_path
            ]
        else:
            cmd = [
                "ffmpeg", "-nostdin", "-y", "-i", full_path, "-vn",
                "-ac", "2", "-ar", "44100", "-c:a", "libmp3lame", "-b:a", "320k", "-f", "mp3", tmp_path
            ]
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL
        )
        try:
            rc = await asyncio.wait_for(proc.wait(), timeout=120)
        except BaseException:
            await _kill_wait(proc)
            try:
                if os.path.exists(tmp_path): os.remove(tmp_path)
            except OSError:
                pass
            raise
        if rc != 0 or not os.path.isfile(tmp_path) or os.path.getsize(tmp_path) < 1024:
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except OSError:
                pass
            raise RuntimeError(f"ffmpeg exit {rc}")
        os.replace(tmp_path, final_path)
        _prune_transcode_cache(max_files=6)
        return final_path


async def handle_stream_nas(request):
    src_id = request.query.get("src", "").strip()
    rel = request.query.get("path", "")
    if not rel:
        return web.Response(status=400, text="Missing path")
    if not rel.lower().endswith(AUDIO_EXTS):
        return web.Response(status=404, text="Not an audio file")
    src = get_nas_source(src_id)
    if not src:
        return web.Response(status=404, text="NAS source not found")

    ext = os.path.splitext(rel)[1].lower()
    req_ext = os.path.splitext(request.path)[1].lower() or ".mp3"
    is_mp3 = (ext == ".mp3")
    mime_map = {
        ".wav": "audio/wav",
        ".flac": "audio/flac",
        ".m4a": "audio/mp4",
        ".mp3": "audio/mpeg",
    }
    if src.get("kind") == "local":
        try:
            full_path, _ = _local_safe_join(src["path"], rel)
        except Exception as e:
            return web.Response(status=400, text=str(e))
        if not os.path.isfile(full_path):
            return web.Response(status=404, text="Local file not found")

        # Probe codec/channels (cached in RAM) so standard 2ch Lossless WAV/FLAC/M4A/MP3 stream 100% bit-perfect raw (0% CPU, zero MP3 compression).
        # Only DTS 5.1/6.1, >2ch surround, or exotic formats (APE/DSF/WMA...) are decoded once to Lossless WAV/FLAC cache in /tmp/tbv_media_cache/.
        try:
            info = await asyncio.to_thread(_probe_stream_codec, full_path)
        except Exception:
            info = {"codec": "", "channels": 0}
        codec = info.get("codec", "")
        channels = info.get("channels", 0)

        direct_ok = False
        if ext == req_ext:
            if ext == ".wav" and codec.startswith("pcm_") and (0 < channels <= 2):
                direct_ok = True
            elif ext == ".flac" and codec == "flac" and (0 < channels <= 2):
                direct_ok = True
            elif ext == ".m4a" and codec in ("aac", "alac") and (0 < channels <= 2):
                direct_ok = True
            elif ext == ".mp3" and (channels <= 2):
                direct_ok = True

        if direct_ok:
            return await _stream_local_range(request, full_path, mime_map.get(ext, "application/octet-stream"))

        out_fmt = "flac" if req_ext == ".flac" else ("mp3" if req_ext == ".mp3" else "wav")
        out_mime = mime_map.get("." + out_fmt, "audio/wav")
        try:
            cache_file = await _get_or_transcode_cached(full_path, out_fmt=out_fmt)
            return await _stream_local_range(request, cache_file, out_mime)
        except Exception as e:
            print(f"[TBV Media] Cached lossless decode error ({rel}): {e}", flush=True)
            return web.Response(status=500, text="Decode failed")

    # SMB source (v1.3.4 concurrent-safe: never reset connection cache on read!)
    try:
        smbclient = _smb_register(src, reset=False)
        full_path, _ = _smb_safe_join(src, rel)
    except Exception as e:
        print(f"[TBV Media] NAS register error: {e}", flush=True)
        return web.Response(status=500, text=str(e))

    try:
        fobj = await asyncio.to_thread(lambda: smbclient.open_file(full_path, mode="rb"))
    except Exception as e:
        print(f"[TBV Media] NAS open error ({rel}): {e}", flush=True)
        return web.Response(status=404, text="NAS file not found")

    smb_direct = (ext == req_ext and ext in (".wav", ".flac", ".m4a", ".mp3"))
    smb_mime = mime_map.get(req_ext, "audio/mpeg")
    resp = web.StreamResponse(status=200, headers={"Content-Type": smb_mime, "Cache-Control": "no-store", **_video_cors_headers()})
    await resp.prepare(request)

    if smb_direct:
        try:
            while True:
                chunk = await asyncio.to_thread(fobj.read, 65536)
                if not chunk:
                    break
                await resp.write(chunk)
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            try:
                await asyncio.to_thread(fobj.close)
            except Exception:
                pass
        return resp

    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-i", "pipe:0", "-vn", "-c:a", "libmp3lame", "-b:a", "320k", "-ar", "44100", "-ac", "2",
        "-f", "mp3", "pipe:1",
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
    )

    async def feed_stdin():
        try:
            while True:
                chunk = await asyncio.to_thread(fobj.read, 65536)
                if not chunk:
                    break
                proc.stdin.write(chunk)
                await proc.stdin.drain()
        except Exception:
            pass
        finally:
            try:
                proc.stdin.close()
            except Exception:
                pass
            try:
                await asyncio.to_thread(fobj.close)
            except Exception:
                pass

    feeder = asyncio.create_task(feed_stdin())
    try:
        while True:
            out_chunk = await proc.stdout.read(32768)
            if not out_chunk:
                break
            await resp.write(out_chunk)
    except (ConnectionError, ConnectionResetError, BrokenPipeError, asyncio.CancelledError):
        pass
    finally:
        feeder.cancel()
        try:
            proc.kill()
            await proc.wait()
        except Exception:
            pass
    return resp


async def handle_stream_nas_video(request):
    src_id = request.query.get("src", "").strip()
    rel = request.query.get("path", "")
    if not rel or not rel.lower().endswith(VIDEO_EXTS):
        return web.Response(status=404, text="Not a video file")
    src = get_nas_source(src_id)
    if not src:
        return web.Response(status=404, text="NAS source not found")

    if src.get("kind") == "local":
        try:
            full_path, _ = _local_safe_join(src["path"], rel)
        except Exception as e:
            return web.Response(status=400, text=str(e))
        return await _stream_local_range(request, full_path, "video/mp4")

    # SMB video stream
    try:
        smbclient = _smb_register(src, reset=False)
        full_path, _ = _smb_safe_join(src, rel)
        fobj = await asyncio.to_thread(lambda: smbclient.open_file(full_path, mode="rb"))
    except Exception as e:
        return web.Response(status=404, text=f"SMB video open error: {e}")

    ctype = mimetypes.guess_type(rel)[0] or "video/mp4"
    resp = web.StreamResponse(status=200, headers={"Content-Type": ctype, "Cache-Control": "no-store", **_video_cors_headers()})
    await resp.prepare(request)
    try:
        while True:
            chunk = await asyncio.to_thread(fobj.read, 131072)
            if not chunk:
                break
            await resp.write(chunk)
    except (ConnectionError, ConnectionResetError, BrokenPipeError, asyncio.CancelledError):
        pass
    finally:
        try:
            await asyncio.to_thread(fobj.close)
        except Exception:
            pass
    return resp


async def handle_update_ytdlp(request):
    is_admin, _ = get_req_auth(request)
    if not is_admin:
        return web.json_response({"success": False, "message": "Chỉ Admin mới được cập nhật yt-dlp!"}, status=403)
    try:
        proc = await asyncio.create_subprocess_exec(
            "pip", "install", "--no-cache-dir", "--break-system-packages", "-U", "yt-dlp[default]",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=120)
        except BaseException:
            await _kill_wait(proc)
            raise
        if proc.returncode != 0:
            proc = await asyncio.create_subprocess_exec(
                "pip", "install", "--no-cache-dir", "-U", "yt-dlp[default]",
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            try:
                stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=120)
            except BaseException:
                await _kill_wait(proc)
                raise
        ok = (proc.returncode == 0)
        return web.json_response({"success": ok, "message": "Đã cập nhật yt-dlp mới nhất!" if ok else stderr.decode(errors="ignore")[-300:]})
    except Exception as e:
        return web.json_response({"success": False, "message": str(e)}, status=500)


async def on_startup(app):
    global _PREFETCH_EVENT, _USER_IDLE_EVENT, _PREFETCH_TASKS
    _PREFETCH_EVENT = asyncio.Event()
    _USER_IDLE_EVENT = asyncio.Event()
    _USER_IDLE_EVENT.set()
    _get_http_session()
    app["bg_task"] = asyncio.create_task(background_loop())
    _PREFETCH_TASKS = [asyncio.create_task(_prefetch_worker_loop(i)) for i in range(2)]


async def on_cleanup(app):
    global _HTTP_SESSION
    t = app.get("bg_task")
    if t:
        t.cancel()
    for pt in _PREFETCH_TASKS:
        pt.cancel()
    if _HTTP_SESSION is not None and not _HTTP_SESSION.closed:
        await _HTTP_SESSION.close()
        _HTTP_SESSION = None
    await _cleanup_old_hls(keep_vid=None, force=True)
    await _cleanup_old_hls_audio(keep_vid=None, force=True)


app = web.Application()
app.on_startup.append(on_startup)
app.on_cleanup.append(on_cleanup)
app.router.add_get("/", handle_index)
app.router.add_get("/api/targets", handle_targets)
app.router.add_post("/api/targets/visibility", handle_targets_visibility)
app.router.add_get("/api/ha/config", handle_ha_config_get)
app.router.add_post("/api/ha/config", handle_ha_config_post)
app.router.add_get("/api/search", handle_search)
app.router.add_get("/api/feed", handle_feed)
app.router.add_post("/api/prefetch", handle_prefetch)
app.router.add_get("/api/prefetch/status", handle_prefetch_status)
app.router.add_get("/api/history", handle_history_get)
app.router.add_post("/api/history/add", handle_history_add)
app.router.add_post("/api/history/delete", handle_history_delete)
app.router.add_get("/api/radio", handle_radio)
app.router.add_get("/api/state", handle_state)
app.router.add_post("/api/play", handle_play)
app.router.add_post("/api/control", handle_control)
app.router.add_post("/api/update-ytdlp", handle_update_ytdlp)
app.router.add_get("/stream/audio/{vid}", handle_stream_audio)
app.router.add_route("OPTIONS", "/stream/audio/{vid}", handle_stream_video_options)
app.router.add_get("/stream/video/{vid}", handle_stream_video)
app.router.add_route("OPTIONS", "/stream/video/{vid}", handle_stream_video_options)
app.router.add_get("/stream/hls/{vid}/index.m3u8", handle_stream_hls_m3u8)
app.router.add_get("/stream/hls/{vid}/{seg}", handle_stream_hls_seg)
app.router.add_get("/stream/hls-audio/{vid}/index.m3u8", handle_stream_hls_audio_m3u8)
app.router.add_route("OPTIONS", "/stream/hls-audio/{vid}/index.m3u8", handle_stream_video_options)
app.router.add_get("/stream/hls-audio/{vid}/{seg}", handle_stream_hls_audio_seg)
app.router.add_route("OPTIONS", "/stream/hls-audio/{vid}/{seg}", handle_stream_video_options)
app.router.add_get("/stream/radio/{sid}", handle_stream_radio)

# ===========================================================================
# 10-BAND PRO EQUALIZER (Browser Web Audio + LXC ALSA alsaequal)
# ===========================================================================
EQ_BANDS_HZ = [31, 63, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]
EQ_ALSA_CONTROLS = [
    "00. 31 Hz", "01. 63 Hz", "02. 125 Hz", "03. 250 Hz", "04. 500 Hz",
    "05. 1 kHz", "06. 2 kHz", "07. 4 kHz", "08. 8 kHz", "09. 16 kHz",
]
EQ_PRESETS = {
    "flat":     [0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
    "bolero":   [2, 3, 2, 1, 2, 4, 4, 3, 2, 1],
    "bass":     [4, 4, 2, 0, -1, 0, 1, 2, 2, 1],
    "acoustic": [2, 2, 1, 1, 2, 2, 3, 4, 4, 3],
    "pop":      [2, 4, 3, 1, -1, 0, 2, 3, 4, 3],
    "rock":     [5, 4, 2, 0, -1, 1, 3, 4, 5, 4],
    "jazz":     [3, 2, 1, 2, 1, 1, 2, 3, 3, 2],
    "edm":      [6, 5, 3, 0, -2, 0, 2, 4, 5, 5],
}
_ALSA_EQ_AVAIL = None


def _default_eq():
    return {"enabled": False, "preset": "flat", "preamp": 0.0, "bands": [0.0] * 10}


def _norm_eq(raw):
    if not isinstance(raw, dict):
        return _default_eq()
    enabled = bool(raw.get("enabled", False))
    preset = str(raw.get("preset") or "flat").strip().lower()
    try:
        preamp = round(max(-12.0, min(6.0, float(raw.get("preamp", 0.0)))), 1)
    except Exception:
        preamp = 0.0
    raw_bands = raw.get("bands")
    bands = []
    if isinstance(raw_bands, list) and len(raw_bands) == 10:
        for v in raw_bands:
            try:
                f = max(-12.0, min(12.0, float(v)))
            except Exception:
                f = 0.0
            bands.append(round(f, 1))
    else:
        bands = [float(x) for x in EQ_PRESETS.get(preset, EQ_PRESETS["flat"])]
    return {"enabled": enabled, "preset": preset, "preamp": preamp, "bands": bands}


def _check_alsa_eq_sync():
    if IS_HA_ADDON:
        return False
    try:
        r = subprocess.run(
            ["amixer", "-D", "equal", "scontrols"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=2
        )
        return r.returncode == 0 and b"00. 31 Hz" in (r.stdout or b"")
    except Exception:
        return False


def _apply_alsa_eq_sync(eq_cfg):
    global _ALSA_EQ_AVAIL
    if _ALSA_EQ_AVAIL is None or _ALSA_EQ_AVAIL is False:
        _ALSA_EQ_AVAIL = _check_alsa_eq_sync()
    if not _ALSA_EQ_AVAIL:
        return False
    enabled = bool(eq_cfg.get("enabled", False))
    preamp = float(eq_cfg.get("preamp", 0.0) or 0.0)
    bands = eq_cfg.get("bands") or [0.0] * 10
    # CAPS Eq10 in alsaequal maps 0..100% across -48dB..+24dB (72dB span), so 0dB = 66%
    cmds = []
    for i, ctrl in enumerate(EQ_ALSA_CONTROLS):
        raw_db = (float(bands[i]) + preamp) if (enabled and i < len(bands)) else 0.0
        db = max(-24.0, min(12.0, raw_db))
        pct = max(0, min(100, int(round(66.0 + db * (100.0 / 72.0)))))
        cmds.append(f"amixer -q -D equal sset '{ctrl}' {pct}% 2>/dev/null")
    try:
        subprocess.run(["sh", "-c", "; ".join(cmds)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=4)
        return True
    except Exception:
        return False


def _remote_eq_base_url():
    cfg = get_ha_cfg()
    host = (cfg.get("mpd_35_host") or "").strip()
    if not host or host in ("127.0.0.1", "localhost"):
        return ""
    return f"http://{host}:6601"


def _remote_eq_headers():
    k = os.environ.get("TBV_EQ_KEY", "").strip() or str(OPTIONS.get("eq_key") or "").strip()
    if not k:
        kp = os.environ.get("TBV_EQ_KEY_FILE", "/etc/tbv-alsa-eq.key")
        try:
            if os.path.isfile(kp):
                with open(kp, "r", encoding="utf-8") as f:
                    k = f.read().strip()
        except Exception:
            pass
    return {"X-EQ-Token": k} if k else {}


async def _check_remote_eq():
    base_url = _remote_eq_base_url()
    if not base_url:
        return False
    try:
        timeout = ClientTimeout(total=3.0)
        async with ClientSession(timeout=timeout) as sess:
            async with sess.get(f"{base_url}/status", headers=_remote_eq_headers()) as r:
                if r.status == 200:
                    d = await r.json()
                    return bool(d.get("alsa_available"))
    except Exception:
        pass
    return False


async def _apply_remote_eq(eq_cfg):
    base_url = _remote_eq_base_url()
    if not base_url:
        return False
    try:
        timeout = ClientTimeout(total=5.0)
        async with ClientSession(timeout=timeout) as sess:
            async with sess.post(f"{base_url}/eq", json=eq_cfg, headers=_remote_eq_headers()) as r:
                if r.status == 200:
                    d = await r.json()
                    return bool(d.get("ok"))
    except Exception:
        pass
    return False


async def _check_any_alsa_eq():
    global _ALSA_EQ_AVAIL
    if _remote_eq_base_url():
        remote_ok = await _check_remote_eq()
        _ALSA_EQ_AVAIL = bool(remote_ok)
        return _ALSA_EQ_AVAIL
    local_ok = await asyncio.to_thread(_check_alsa_eq_sync)
    _ALSA_EQ_AVAIL = bool(local_ok)
    return _ALSA_EQ_AVAIL


async def _apply_any_alsa_eq(eq_cfg):
    global _ALSA_EQ_AVAIL
    if _remote_eq_base_url():
        remote_ok = await _apply_remote_eq(eq_cfg)
        if remote_ok:
            _ALSA_EQ_AVAIL = True
            return True
        return False
    local_ok = await asyncio.to_thread(_apply_alsa_eq_sync, eq_cfg)
    if local_ok:
        _ALSA_EQ_AVAIL = True
        return True
    return False


async def handle_eq_get(request):
    global _ALSA_EQ_AVAIL
    is_admin, user_key = get_req_auth(request)
    bucket = get_user_bucket(is_admin, user_key)
    eq_cfg = _norm_eq(bucket.get("eq"))
    if is_admin:
        if not _ALSA_EQ_AVAIL:
            await _check_any_alsa_eq()
    return web.json_response({
        "success": True,
        "eq": eq_cfg,
        "alsa_available": bool(_ALSA_EQ_AVAIL) if is_admin else False,
    })


async def handle_eq_post(request):
    is_admin, user_key = get_req_auth(request)
    bucket = get_user_bucket(is_admin, user_key)
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"success": False, "message": "Dữ liệu EQ không hợp lệ"}, status=400)
    eq_cfg = _norm_eq(body)
    bucket["eq"] = eq_cfg
    save_state()
    alsa_ok = False
    if is_admin:
        alsa_ok = await _apply_any_alsa_eq(eq_cfg)
    return web.json_response({
        "success": True,
        "eq": eq_cfg,
        "alsa_applied": alsa_ok,
        "alsa_available": bool(_ALSA_EQ_AVAIL) if is_admin else False,
    })



async def _apply_mpd_crossfade(sec: int):
    sec = max(0, min(12, int(sec or 0)))
    try:
        cfg = get_ha_cfg()
        for hk, pk in (("mpd_35_host", "mpd_35_port"), ("mpd_bt_host", "mpd_bt_port")):
            h = cfg.get(hk)
            if h:
                try:
                    await mpd_command(h, cfg.get(pk) or 6600, [f"crossfade {sec}"])
                except Exception:
                    pass
    except Exception:
        pass


async def handle_crossfade_get(request):
    sec = max(0, min(12, int(STATE.get("crossfade") or 0)))
    return web.json_response({"success": True, "seconds": sec})


async def handle_crossfade_post(request):
    is_admin, _ = get_req_auth(request)
    if not is_admin:
        return web.json_response({"success": False, "message": "Chỉ Admin mới được chỉnh crossfade"}, status=403)
    try:
        body = await request.json()
        sec = max(0, min(12, int(float(body.get("seconds") or 0))))
    except Exception:
        return web.json_response({"success": False, "message": "Dữ liệu không hợp lệ"}, status=400)
    STATE["crossfade"] = sec
    save_state()
    await _apply_mpd_crossfade(sec)
    return web.json_response({"success": True, "seconds": sec})


async def on_startup_eq(app_obj):
    eq_cfg = _norm_eq(STATE.get("eq"))
    await _apply_any_alsa_eq(eq_cfg)
    await _apply_mpd_crossfade(int(STATE.get("crossfade") or 0))

app.on_startup.append(on_startup_eq)

# === Synced Lyrics Engine (Local .lrc + Embedded Tags + LRCLIB) ===
_LYRICS_CACHE = {}

def _clean_lyrics_query(raw_title):
    s = str(raw_title or "").strip()
    s = re.sub(r"\.(mp3|flac|wav|m4a|aac|ogg|opus|wma|dsf|dff|ape|wv|aiff|aif|mp4|mkv)$", "", s, flags=re.I)
    s = re.sub(r"^\s*(?:\(\d{1,3}\)|\[\d{1,3}\]|\d{1,3}[\.\-_\)])\s*", "", s)
    s = re.sub(r"\[[^\]]*(?:wav|flac|mp3|dts|lossless|hi-?res|24-?96|320k|cd|official|mv|video|audio|lyric|hd|4k)[^\]]*\]", "", s, flags=re.I)
    s = re.sub(r"\([^\)]*(?:official|mv|music video|lyric|audio|live|hd|4k|remaster)[^\)]*\)", "", s, flags=re.I)
    s = re.sub(r"[_]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip(" -·•")
    return s

def _parse_lrc_lines(lrc_text):
    lines = []
    for raw in str(lrc_text or "").splitlines():
        matches = list(re.finditer(r"\[(\d{1,2}):(\d{2})(?:[\.:](\d{1,3}))?\]", raw))
        if not matches:
            continue
        text = re.sub(r"\[\d{1,2}:\d{2}(?:[\.:]\d{1,3})?\]", "", raw).strip()
        if not text:
            continue
        for m in matches:
            mm = int(m.group(1))
            ss = int(m.group(2))
            frac = m.group(3) or "0"
            if len(frac) == 1:
                ms = int(frac) * 100
            elif len(frac) == 2:
                ms = int(frac) * 10
            else:
                ms = int(frac[:3])
            t = round(mm * 60 + ss + ms / 1000.0, 2)
            lines.append({"t": t, "text": text})
    lines.sort(key=lambda x: x["t"])
    return lines

def _read_local_lyrics_sync(full_path):
    # 1. Sidecar .lrc file
    base, _ = os.path.splitext(full_path)
    for cand in (base + ".lrc", base + ".LRC"):
        if os.path.isfile(cand):
            try:
                raw = open(cand, "r", encoding="utf-8", errors="ignore").read()
                synced = _parse_lrc_lines(raw)
                if synced or raw.strip():
                    return {"source": "File .lrc", "synced": synced, "plain": raw.strip()}
            except Exception:
                pass
    # 2. Embedded lyrics via ffprobe
    try:
        out = subprocess.check_output(
            ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", full_path],
            timeout=4, stderr=subprocess.DEVNULL
        )
        tags = (json.loads(out.decode("utf-8", errors="ignore") or "{}").get("format") or {}).get("tags") or {}
        for k, v in tags.items():
            kl = str(k).lower()
            if any(x in kl for x in ("lyric", "uslt", "sylt")) and str(v or "").strip():
                raw = str(v).strip()
                synced = _parse_lrc_lines(raw)
                return {"source": "Lời nhúng trong file", "synced": synced, "plain": raw}
    except Exception:
        pass
    return None

async def _fetch_lrclib(title, artist="", duration=0, custom_q=""):
    q_clean = _clean_lyrics_query(custom_q or title)
    if not q_clean:
        return None
    headers = {"User-Agent": "TBV-Media/2.6.0 (https://github.com/Tanbovo/tbv-ha-addons)"}
    timeout = ClientTimeout(total=8)
    async with ClientSession(timeout=timeout, headers=headers) as sess:
        # Try exact /api/get when artist & title available and no custom override
        if not custom_q and artist and q_clean:
            params = {"track_name": q_clean, "artist_name": artist}
            if duration and duration > 10:
                params["duration"] = str(int(duration))
            try:
                async with sess.get("https://lrclib.net/api/get", params=params) as r:
                    if r.status == 200:
                        d = await r.json()
                        sl = d.get("syncedLyrics") or ""
                        pl = d.get("plainLyrics") or ""
                        if sl or pl:
                            return {
                                "source": "LRCLIB",
                                "track": d.get("trackName") or q_clean,
                                "artist": d.get("artistName") or artist,
                                "synced": _parse_lrc_lines(sl),
                                "plain": pl.strip(),
                            }
            except Exception:
                pass

        # Fallback: /api/search with flexible query
        queries = []
        if custom_q:
            queries.append(q_clean)
        else:
            if " - " in q_clean:
                queries.append(q_clean)
                parts = [p.strip() for p in q_clean.split(" - ") if p.strip()]
                if len(parts) >= 2:
                    queries.append(parts[1] + " " + parts[0])
                    queries.append(parts[-1])
            else:
                if artist and artist.lower() not in q_clean.lower():
                    queries.append(f"{q_clean} {artist}")
                queries.append(q_clean)

        seen_q = set()
        for q in queries:
            if not q or q in seen_q:
                continue
            seen_q.add(q)
            try:
                async with sess.get("https://lrclib.net/api/search", params={"q": q}) as r:
                    if r.status != 200:
                        continue
                    arr = await r.json()
                    if not isinstance(arr, list) or not arr:
                        continue
                    # Prefer synced lyrics, closest duration if provided
                    def score(item):
                        has_sync = 1 if item.get("syncedLyrics") else 0
                        has_plain = 1 if item.get("plainLyrics") else 0
                        dur_diff = abs(float(item.get("duration") or 0) - float(duration or 0)) if duration else 0
                        return (-has_sync, -has_plain, dur_diff)
                    arr.sort(key=score)
                    best = arr[0]
                    sl = best.get("syncedLyrics") or ""
                    pl = best.get("plainLyrics") or ""
                    if sl or pl:
                        return {
                            "source": "LRCLIB",
                            "track": best.get("trackName") or q_clean,
                            "artist": best.get("artistName") or "",
                            "synced": _parse_lrc_lines(sl),
                            "plain": pl.strip(),
                        }
            except Exception:
                continue
    return None

async def handle_lyrics(request):
    title = request.query.get("title", "").strip()
    artist = request.query.get("artist", "").strip()
    src_id = request.query.get("src", "").strip()
    rel = request.query.get("path", "").strip()
    custom_q = request.query.get("q", "").strip()
    try:
        dur = int(float(request.query.get("duration") or 0))
    except Exception:
        dur = 0

    cache_key = f"{custom_q}|{src_id}|{rel}|{title}|{artist}"
    if cache_key in _LYRICS_CACHE:
        return web.json_response(_LYRICS_CACHE[cache_key])

    res = None
    # 1. Check local NAS .lrc or embedded tags if no manual override query
    if not custom_q and src_id and rel:
        src_obj = get_nas_source(src_id)
        if src_obj and src_obj.get("kind") == "local":
            try:
                full_path, _ = _local_safe_join(src_obj["path"], rel)
                res = await asyncio.to_thread(_read_local_lyrics_sync, full_path)
            except Exception:
                res = None

    # 2. Fetch from LRCLIB
    if not res:
        res = await _fetch_lrclib(title, artist, dur, custom_q=custom_q)

    if res:
        payload = {"success": True, **res}
    else:
        payload = {"success": False, "message": "Chưa tìm thấy lời bài hát. Hãy thử gõ lại tên bài ngắn gọn rồi bấm Tìm lại!"}

    if len(_LYRICS_CACHE) > 400:
        _LYRICS_CACHE.clear()
    _LYRICS_CACHE[cache_key] = payload
    return web.json_response(payload)

app.router.add_get("/api/eq", handle_eq_get)
app.router.add_get("/api/lyrics", handle_lyrics)
app.router.add_post("/api/eq", handle_eq_post)
app.router.add_get("/api/crossfade", handle_crossfade_get)
app.router.add_post("/api/crossfade", handle_crossfade_post)
app.router.add_get("/api/nas/sources", handle_nas_sources_get)
app.router.add_post("/api/nas/sources", handle_nas_sources_post)
app.router.add_delete("/api/nas/sources/{sid}", handle_nas_sources_delete)
app.router.add_get("/api/nas/list", handle_nas_list)
app.router.add_get("/api/nas/search", handle_nas_search)
app.router.add_get("/api/nas/probe", handle_nas_probe)
app.router.add_get("/api/nas/art", handle_nas_art)
app.router.add_post("/api/nas/play-folder", handle_nas_play_folder)
app.router.add_get("/stream/nas.mp3", handle_stream_nas)
app.router.add_get("/stream/nas.wav", handle_stream_nas)
app.router.add_get("/stream/nas.flac", handle_stream_nas)
app.router.add_get("/stream/nas.m4a", handle_stream_nas)
app.router.add_get("/stream/nas-video", handle_stream_nas_video)


# === SIGNED CAST STREAM TOKENS (v2.4.0 — Android Native Google Cast over WAN/Nginx) ===
import secrets as _cast_secrets
_CAST_TOKENS = {}
_CAST_TOKEN_TTL = 10800  # 3 hours

def _prune_cast_tokens():
    now = time.time()
    expired = [k for k, v in _CAST_TOKENS.items() if now >= v.get("exp", 0)]
    for k in expired:
        _CAST_TOKENS.pop(k, None)
    if len(_CAST_TOKENS) > 250:
        oldest = sorted(_CAST_TOKENS.items(), key=lambda kv: kv[1].get("exp", 0))[:100]
        for k, _ in oldest:
            _CAST_TOKENS.pop(k, None)

async def handle_cast_token(request):
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"success": False, "message": "Invalid JSON"}, status=400)
    item_type = str(body.get("type") or "youtube").lower()
    mode = str(body.get("mode") or "audio").lower()
    item_id = str(body.get("id") or "")
    src = str(body.get("src") or "")
    if not item_id:
        return web.json_response({"success": False, "message": "Missing id"}, status=400)

    if item_type == "radio":
        internal_path = f"/stream/radio/{urllib.parse.quote(item_id, safe='')}.mp3"
        filename = "radio.mp3"
        content_type = "audio/mpeg"
    elif item_type == "nas":
        if mode == "video":
            internal_path = f"/stream/nas-video?src={urllib.parse.quote(src)}&path={urllib.parse.quote(item_id)}"
            filename = "video.mp4"
            content_type = "video/mp4"
        else:
            lower_id = item_id.lower()
            if lower_id.endswith(".flac"):
                ext, content_type = ".flac", "audio/flac"
            elif lower_id.endswith(".m4a"):
                ext, content_type = ".m4a", "audio/mp4"
            elif lower_id.endswith(".mp3"):
                ext, content_type = ".mp3", "audio/mpeg"
            else:
                ext, content_type = ".wav", "audio/wav"
            internal_path = f"/stream/nas{ext}?src={urllib.parse.quote(src)}&path={urllib.parse.quote(item_id)}&client=browser"
            filename = f"audio{ext}"
    else:
        if mode == "video":
            internal_path = f"/stream/video/{urllib.parse.quote(item_id, safe='')}.mp4"
            filename = "video.mp4"
            content_type = "video/mp4"
        else:
            internal_path = f"/stream/audio/{urllib.parse.quote(item_id, safe='')}.mp3"
            filename = "audio.mp3"
            content_type = "audio/mpeg"

    _prune_cast_tokens()
    tok = _cast_secrets.token_urlsafe(24)
    is_admin, user_key = get_req_auth(request)
    _CAST_TOKENS[tok] = {
        "internal_path": internal_path,
        "content_type": content_type,
        "role": "admin" if is_admin else "user",
        "user": user_key,
        "exp": time.time() + _CAST_TOKEN_TTL,
    }
    return web.json_response({
        "success": True,
        "token": tok,
        "path": f"./cast-stream/{tok}/{filename}",
        "contentType": content_type,
    })

async def handle_cast_stream_options(request):
    return web.Response(status=204, headers={
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "GET, HEAD, OPTIONS",
        "Access-Control-Allow-Headers": "Range, Content-Type, Accept",
    })

async def handle_cast_stream(request):
    tok = request.match_info.get("tok", "")
    entry = _CAST_TOKENS.get(tok)
    if not entry or time.time() >= entry.get("exp", 0):
        return web.Response(status=403, text="Cast token expired or invalid")

    target_url = f"http://127.0.0.1:{PORT}{entry['internal_path']}"
    fwd_headers = {
        "X-TBV-Role": entry.get("role", "user"),
        "X-TBV-User": entry.get("user", "guest"),
    }
    if "Range" in request.headers:
        fwd_headers["Range"] = request.headers["Range"]

    timeout = ClientTimeout(total=None, connect=15, sock_read=60)
    try:
        async with ClientSession(timeout=timeout) as session:
            async with session.request(request.method, target_url, headers=fwd_headers) as upstream:
                resp_headers = {
                    "Content-Type": upstream.headers.get("Content-Type", entry["content_type"]),
                    "Accept-Ranges": upstream.headers.get("Accept-Ranges", "bytes"),
                    "Access-Control-Allow-Origin": "*",
                    "Access-Control-Expose-Headers": "Content-Length, Content-Range, Accept-Ranges",
                }
                for h in ("Content-Length", "Content-Range"):
                    if h in upstream.headers:
                        resp_headers[h] = upstream.headers[h]
                if request.method == "HEAD":
                    return web.Response(status=upstream.status, headers=resp_headers)
                resp = web.StreamResponse(status=upstream.status, headers=resp_headers)
                await resp.prepare(request)
                async for chunk in upstream.content.iter_chunked(65536):
                    if not chunk:
                        break
                    await resp.write(chunk)
                await resp.write_eof()
                return resp
    except (ConnectionResetError, asyncio.CancelledError):
        return web.Response(status=499)
    except Exception as e:
        print(f"[TBV Media] Cast stream error: {e}", flush=True)
        return web.Response(status=502, text="Cast stream error")

app.router.add_post("/api/cast-token", handle_cast_token)
app.router.add_get("/cast-stream/{tok}/{fname}", handle_cast_stream)


# ================= IPTV / LIVE TV (ADMIN-MANAGED M3U) =================
import urllib.parse as _iptv_urlparse

DEFAULT_IPTV_SOURCES = [
    {
        "id": "vn_fta_public",
        "name": "Truyen hinh Viet Nam (FTA Cong khai)",
        "url": "https://iptv-org.github.io/iptv/countries/vn.m3u",
        "enabled": True,
    }
]
_IPTV_CACHE = {"ts": 0.0, "channels": [], "key": ""}
_IPTV_CACHE_TTL = 900.0


def _ensure_iptv_sources():
    srcs = STATE.get("iptv_sources")
    if not isinstance(srcs, list) or len(srcs) == 0:
        STATE["iptv_sources"] = [dict(x) for x in DEFAULT_IPTV_SOURCES]
    return STATE["iptv_sources"]


_IPTV_DNS_CACHE = {}

def _iptv_is_safe_url(raw_url: str) -> bool:
    ck = None
    now = time.time()
    try:
        u = _iptv_urlparse.urlparse((raw_url or "").strip())
        if u.scheme not in ("http", "https") or not u.hostname:
            return False
        host = u.hostname.strip().lower()
        if host in ("localhost", "ip6-localhost", "metadata.google.internal") or host.endswith(".local"):
            return False
        port = u.port or (443 if u.scheme == "https" else 80)
        ck = (host, port)
        ent = _IPTV_DNS_CACHE.get(ck)
        if ent and now < ent[1]:
            return ent[0]
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        ok = bool(infos)
        for info in infos:
            ip = ipaddress.ip_address(info[4][0])
            if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
                ip = ip.ipv4_mapped
            if not ip.is_global:
                ok = False
                break
        if len(_IPTV_DNS_CACHE) > 2000:
            _IPTV_DNS_CACHE.clear()
        _IPTV_DNS_CACHE[ck] = (ok, now + (650.0 if ok else 60.0))
        return ok
    except Exception:
        if ck is not None:
            if len(_IPTV_DNS_CACHE) > 2000:
                _IPTV_DNS_CACHE.clear()
            _IPTV_DNS_CACHE[ck] = (False, now + 60.0)
        return False

async def _iptv_is_safe_url_async(raw_url: str) -> bool:
    return await asyncio.get_running_loop().run_in_executor(None, _iptv_is_safe_url, raw_url)

async def _iptv_safe_get(sess: ClientSession, url: str, headers=None, max_hops: int = 4):
    cur = (url or "").strip()
    for _ in range(max_hops + 1):
        if not cur or not await _iptv_is_safe_url_async(cur):
            raise ValueError("Blocked unsafe IPTV URL")
        resp = await sess.get(cur, headers=headers, allow_redirects=False)
        if resp.status in (301, 302, 303, 307, 308):
            loc = (resp.headers.get("Location") or "").strip()
            resp.release()
            if not loc:
                raise ValueError("Empty redirect")
            cur = _iptv_urlparse.urljoin(cur, loc)
            continue
        return resp, cur
    raise ValueError("Too many redirects")

async def _iptv_read_text_limited(resp, max_bytes: int) -> str:
    buf = bytearray()
    async for chunk in resp.content.iter_chunked(65536):
        if not chunk:
            break
        remaining = max_bytes - len(buf)
        if remaining <= 0:
            break
        buf.extend(chunk[:remaining])
        if len(buf) >= max_bytes:
            break
    return buf.decode("utf-8", errors="ignore")


def _parse_m3u_text(text: str, source_name: str):
    channels = []
    cur = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#EXTINF"):
            name = line.split(",", 1)[1].strip() if "," in line else "Kenh TV"
            logo_m = re.search(r'tvg-logo="([^"]*)"', line)
            grp_m = re.search(r'group-title="([^"]*)"', line)
            cur = {
                "name": name or "Kenh TV",
                "logo": logo_m.group(1).strip() if logo_m else "",
                "group": (grp_m.group(1).strip() if grp_m else "") or source_name or "Khac",
                "source": source_name,
                "ua": "",
                "referer": "",
            }
        elif line.startswith("#EXTVLCOPT:") and cur is not None:
            opt = line[len("#EXTVLCOPT:"):].strip()
            low = opt.lower()
            if low.startswith("http-user-agent="):
                cur["ua"] = opt.split("=", 1)[1].strip()
            elif low.startswith("http-referrer=") or low.startswith("http-referer="):
                cur["referer"] = opt.split("=", 1)[1].strip()
        elif not line.startswith("#") and (line.startswith("http://") or line.startswith("https://")):
            if cur is None:
                cur = {"name": "Kenh TV", "logo": "", "group": source_name or "Khac", "source": source_name, "ua": "", "referer": ""}
            cur["url"] = line
            channels.append(cur)
            cur = None
    return channels


_IPTV_SRC_CACHE = {}   # sid -> {"ts": float, "url": str, "channels": list}
_IPTV_HEALTH = {}      # stream_url -> {"status": "ok"|"dead", "code": int, "ms": int, "ts": float}
_IPTV_HEALTH_TTL = 1800.0


def _norm_ch_key(name: str) -> str:
    s = (name or "").lower()
    s = re.sub(r"\([^)]*\)", " ", s)
    s = re.sub(r"\[[^\]]*\]", " ", s)
    s = re.sub(r"\b(fhd|uhd|hd|sd|4k|1080p|720p|576p|480p|backup|link\s*\d+)\b", " ", s)
    s = re.sub(r"[^a-z0-9\u00c0-\u1ef9]+", " ", s).strip()
    return s or (name or "").strip().lower()


async def _fetch_single_source_channels(src_obj: dict, force: bool = False):
    sid = src_obj.get("id") or ""
    u = (src_obj.get("url") or "").strip()
    sname = src_obj.get("name") or "IPTV"
    now = time.time()
    cached = _IPTV_SRC_CACHE.get(sid)
    if not force and cached and cached.get("url") == u and (now - cached.get("ts", 0)) < _IPTV_CACHE_TTL:
        return cached["channels"]
    if not u or not await _iptv_is_safe_url_async(u):
        return []
    chs = []
    timeout = ClientTimeout(total=15)
    try:
        async with ClientSession(timeout=timeout) as sess:
            resp, _ = await _iptv_safe_get(sess, u, headers={"User-Agent": "TBV-Media/2.6"}, max_hops=4)
            async with resp:
                if resp.status == 200:
                    txt = await _iptv_read_text_limited(resp, 15 * 1024 * 1024)
                    for ch in _parse_m3u_text(txt, sname):
                        ch["source_id"] = sid
                        chs.append(ch)
    except Exception as e:
        print(f"[IPTV] Fetch error {u}: {e}")
    if chs or not (cached and cached.get("channels")):
        _IPTV_SRC_CACHE[sid] = {"ts": now if chs else (now - _IPTV_CACHE_TTL + 60.0), "url": u, "channels": chs}
        return chs
    return cached["channels"]


async def _fetch_iptv_channels(force: bool = False):
    srcs = [s for s in _ensure_iptv_sources() if s.get("enabled", True) and s.get("url")]
    now_ck = time.time()
    src_sig = "|".join(f"{s.get('id','')}:{s.get('url','')}" for s in srcs)
    if (not force and _IPTV_CACHE.get("key") == src_sig
            and (now_ck - _IPTV_CACHE.get("ts", 0.0)) < 30.0
            and _IPTV_CACHE.get("channels")):
        return _IPTV_CACHE["channels"]
    merged = []
    by_key = {}
    now = time.time()
    for s in srcs:
        chs = await _fetch_single_source_channels(s, force=force)
        for ch in chs:
            k = _norm_ch_key(ch.get("name") or "")
            h = _IPTV_HEALTH.get(ch["url"])
            h_valid = h if (h and (now - h.get("ts", 0)) < _IPTV_HEALTH_TTL) else None
            st_obj = {
                "url": ch["url"],
                "ua": ch.get("ua") or "",
                "referer": ch.get("referer") or "",
                "source": ch.get("source") or s.get("name") or "IPTV",
                "source_id": ch.get("source_id") or s.get("id") or "",
                "status": h_valid["status"] if h_valid else "unknown",
                "code": h_valid["code"] if h_valid else 0,
                "ms": h_valid["ms"] if h_valid else 0,
            }
            if k in by_key:
                entry = by_key[k]
                if not any(x["url"] == st_obj["url"] for x in entry["streams"]):
                    entry["streams"].append(st_obj)
                if not entry.get("logo") and ch.get("logo"):
                    entry["logo"] = ch["logo"]
            else:
                entry = dict(ch)
                entry["streams"] = [st_obj]
                by_key[k] = entry
                merged.append(entry)
    for entry in merged:
        sts = entry["streams"]
        # Prioritize known-ok over unknown over dead while keeping source order inside each tier
        sts.sort(key=lambda x: 0 if x["status"] == "ok" else (1 if x["status"] == "unknown" else 2))
        entry["url"] = sts[0]["url"]
        entry["ua"] = sts[0]["ua"]
        entry["referer"] = sts[0]["referer"]
        total_st = len(sts)
        alive_st = sum(1 for x in sts if x["status"] == "ok")
        dead_st = sum(1 for x in sts if x["status"] == "dead")
        entry["stream_count"] = total_st
        entry["alive_count"] = alive_st
        entry["dead_count"] = dead_st
        entry["all_dead"] = (total_st > 0 and dead_st == total_st)
    _IPTV_CACHE["ts"] = time.time()
    _IPTV_CACHE["key"] = src_sig
    _IPTV_CACHE["channels"] = merged
    return merged


async def _probe_stream_url(sess: ClientSession, ch: dict, sem: asyncio.Semaphore):
    u = (ch.get("url") or "").strip()
    if not u or not await _iptv_is_safe_url_async(u):
        res = {"status": "dead", "code": 400, "ms": 0, "ts": time.time()}
        _IPTV_HEALTH[u] = res
        return res
    headers = {"User-Agent": ch.get("ua") or "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36"}
    if ch.get("referer"):
        headers["Referer"] = ch["referer"]
    t0 = time.time()
    async with sem:
        try:
            resp, _ = await _iptv_safe_get(sess, u, headers=headers, max_hops=3)
            async with resp:
                ms = int((time.time() - t0) * 1000)
                ok = 200 <= resp.status < 400
                if ok:
                    try:
                        await resp.content.read(256)
                    except Exception:
                        pass
                res = {"status": "ok" if ok else "dead", "code": resp.status, "ms": ms, "ts": time.time()}
        except Exception:
            ms = int((time.time() - t0) * 1000)
            res = {"status": "dead", "code": 0, "ms": ms, "ts": time.time()}
    _IPTV_HEALTH[u] = res
    return res


def _build_source_channel_report(chs: list):
    now = time.time()
    alive = dead = unknown = 0
    rows = []
    for c in chs:
        h = _IPTV_HEALTH.get(c["url"])
        hv = h if (h and (now - h.get("ts", 0)) < _IPTV_HEALTH_TTL) else None
        st = hv["status"] if hv else "unknown"
        if st == "ok":
            alive += 1
        elif st == "dead":
            dead += 1
        else:
            unknown += 1
        rows.append({
            "name": c.get("name") or "Kenh TV",
            "group": c.get("group") or "",
            "url": c["url"],
            "status": st,
            "code": hv["code"] if hv else 0,
            "ms": hv["ms"] if hv else 0,
        })
    return {"total": len(rows), "alive": alive, "dead": dead, "unknown": unknown, "channels": rows}


async def handle_iptv_sources_manage(request):
    is_admin, _ = get_req_auth(request)
    if not is_admin:
        return web.json_response({"success": False, "message": "Chi Admin moi duoc quan ly nguon IPTV!"}, status=403)
    try:
        body = await request.json()
    except Exception:
        body = None
    if not isinstance(body, dict):
        return web.json_response({"success": False, "message": "Du lieu JSON khong hop le"}, status=400)
    sid = (body.get("id") or "").strip()
    action = (body.get("action") or "").strip()
    srcs = _ensure_iptv_sources()
    idx = next((i for i, s in enumerate(srcs) if s.get("id") == sid), -1)
    if idx < 0:
        return web.json_response({"success": False, "message": "Khong tim thay nguon"}, status=404)
    if action == "toggle":
        srcs[idx]["enabled"] = not bool(srcs[idx].get("enabled", True))
    elif action == "move":
        d = body.get("dir")
        if d == "up" and idx > 0:
            srcs[idx - 1], srcs[idx] = srcs[idx], srcs[idx - 1]
        elif d == "down" and idx < len(srcs) - 1:
            srcs[idx + 1], srcs[idx] = srcs[idx], srcs[idx + 1]
    else:
        return web.json_response({"success": False, "message": "Action khong hop le"}, status=400)
    save_state()
    _IPTV_CACHE["ts"] = 0.0
    _iptv_trigger_bg_scan(force_playlist=True)
    return web.json_response({"success": True, "sources": srcs})


async def handle_iptv_source_channels(request):
    is_admin, _ = get_req_auth(request)
    if not is_admin:
        return web.json_response({"success": False, "message": "Chi Admin moi duoc xem danh sach kenh nguon!"}, status=403)
    sid = (request.query.get("id") or "").strip()
    src_obj = next((s for s in _ensure_iptv_sources() if s.get("id") == sid), None)
    if not src_obj:
        return web.json_response({"success": False, "message": "Khong tim thay nguon"}, status=404)
    chs = await _fetch_single_source_channels(src_obj, force=False)
    rep = _build_source_channel_report(chs)
    return web.json_response({"success": True, "source_id": sid, **rep})


async def handle_iptv_check_source(request):
    is_admin, _ = get_req_auth(request)
    if not is_admin:
        return web.json_response({"success": False, "message": "Chi Admin moi duoc kiem tra nguon IPTV!"}, status=403)
    try:
        body = await request.json()
    except Exception:
        body = None
    if not isinstance(body, dict):
        return web.json_response({"success": False, "message": "Du lieu JSON khong hop le"}, status=400)
    sid = (body.get("id") or "").strip()
    src_obj = next((s for s in _ensure_iptv_sources() if s.get("id") == sid), None)
    if not src_obj:
        return web.json_response({"success": False, "message": "Khong tim thay nguon"}, status=404)
    chs = await _fetch_single_source_channels(src_obj, force=True)
    sem = asyncio.Semaphore(12)
    timeout = ClientTimeout(total=6, sock_connect=4, sock_read=4)
    async with ClientSession(timeout=timeout) as sess:
        await asyncio.gather(*(_probe_stream_url(sess, c, sem) for c in chs[:180]))
    rep = _build_source_channel_report(chs)
    return web.json_response({"success": True, "source_id": sid, **rep})


_IPTV_BG_LOCK = asyncio.Lock()
_IPTV_BG_TASK = None
_IPTV_BG_INTERVAL = 600.0

async def _iptv_scan_all_enabled(force_playlist: bool = False):
    if _IPTV_BG_LOCK.locked():
        return
    async with _IPTV_BG_LOCK:
        try:
            sources = [s for s in _ensure_iptv_sources() if s.get("enabled", True)]
            if not sources:
                return
            seen = {}
            for s in sources:
                try:
                    chs = await _fetch_single_source_channels(s, force=force_playlist)
                    for c in chs[:220]:
                        u = (c.get("url") or "").strip()
                        if u and u not in seen:
                            seen[u] = c
                except Exception:
                    continue
            uniq = list(seen.values())
            if not uniq:
                return
            sem = asyncio.Semaphore(10)
            timeout = ClientTimeout(total=6, sock_connect=4, sock_read=4)
            async with ClientSession(timeout=timeout) as sess:
                await asyncio.gather(*(_probe_stream_url(sess, c, sem) for c in uniq), return_exceptions=True)
            ok_n = sum(1 for u in seen if (_IPTV_HEALTH.get(u) or {}).get("status") == "ok")
            dead_n = sum(1 for u in seen if (_IPTV_HEALTH.get(u) or {}).get("status") == "dead")
            _IPTV_CACHE["ts"] = 0.0
            print(f"[IPTV-AUTO] Scanned {len(uniq)} streams (ok={ok_n}, dead={dead_n})", flush=True)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            print(f"[IPTV-AUTO] Scan error: {e}", flush=True)

def _iptv_trigger_bg_scan(force_playlist: bool = True):
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(_iptv_scan_all_enabled(force_playlist=force_playlist))
    except Exception:
        pass

async def _iptv_health_daemon():
    try:
        print("[IPTV-AUTO] Daemon started", flush=True)
        await asyncio.sleep(12)
        while True:
            await _iptv_scan_all_enabled(force_playlist=False)
            await asyncio.sleep(_IPTV_BG_INTERVAL)
    except asyncio.CancelledError:
        return

async def on_startup_iptv(app_obj):
    global _IPTV_BG_TASK
    _IPTV_BG_TASK = asyncio.create_task(_iptv_health_daemon())

async def on_cleanup_iptv(app_obj):
    global _IPTV_BG_TASK
    if _IPTV_BG_TASK and not _IPTV_BG_TASK.done():
        _IPTV_BG_TASK.cancel()
        try:
            await _IPTV_BG_TASK
        except asyncio.CancelledError:
            pass

_IPTV_REPORT_RL = {}
_IPTV_REPORT_URL_RL = {}

async def handle_iptv_report_status(request):
    now = time.time()
    ip = request.remote or "local"
    if ip == "10.0.1.12":
        ip = (request.headers.get("X-Real-IP") or ip).strip()
    if len(_IPTV_REPORT_RL) > 2000:
        _IPTV_REPORT_RL.clear()
    hits = [t for t in _IPTV_REPORT_RL.get(ip, []) if now - t < 60.0]
    if len(hits) >= 30:
        return web.json_response({"success": False, "message": "Rate limit"}, status=429)
    hits.append(now)
    _IPTV_REPORT_RL[ip] = hits
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"success": False}, status=400)
    if not isinstance(body, dict):
        return web.json_response({"success": False}, status=400)
    url = (body.get("url") or "").strip()
    st = (body.get("status") or "").strip().lower()
    if not url or st not in ("ok", "dead"):
        return web.json_response({"success": False}, status=400)
    known = False
    for cached in _IPTV_SRC_CACHE.values():
        if any((c.get("url") or "").strip() == url for c in (cached.get("channels") or [])):
            known = True
            break
    if not known:
        return web.json_response({"success": False}, status=404)
    uk = (ip, url)
    if now - _IPTV_REPORT_URL_RL.get(uk, 0.0) < 30.0:
        return web.json_response({"success": True, "skipped": True})
    if len(_IPTV_REPORT_URL_RL) > 5000:
        _IPTV_REPORT_URL_RL.clear()
    _IPTV_REPORT_URL_RL[uk] = now
    prev_h = _IPTV_HEALTH.get(url)
    if st == "dead" and prev_h and prev_h.get("status") == "ok" and prev_h.get("code") in range(200, 400) and (now - prev_h.get("ts", 0)) < 180.0:
        return web.json_response({"success": True, "skipped": True})
    _IPTV_HEALTH[url] = {
        "status": st,
        "code": 200 if st == "ok" else 0,
        "ms": 0,
        "ts": now if st == "ok" else (now - _IPTV_HEALTH_TTL + 180.0),
    }
    _IPTV_CACHE["ts"] = 0.0
    return web.json_response({"success": True})

async def handle_iptv_sources_get(request):
    is_admin, _ = get_req_auth(request)
    if not is_admin:
        return web.json_response({"success": False, "message": "Chi Admin moi duoc xem nguon IPTV!"}, status=403)
    srcs = _ensure_iptv_sources()
    reports = {}
    for s in srcs:
        sid = s.get("id")
        cached = _IPTV_SRC_CACHE.get(sid) or {}
        chs = cached.get("channels") or []
        if chs:
            rep = _build_source_channel_report(chs)
            reports[sid] = {
                "alive": rep.get("alive", 0),
                "dead": rep.get("dead", 0),
                "total": rep.get("total", len(chs)),
                "unknown": rep.get("unknown", 0),
            }
    return web.json_response({"success": True, "sources": srcs, "reports": reports})


async def handle_iptv_sources_post(request):
    is_admin, _ = get_req_auth(request)
    if not is_admin:
        return web.json_response({"success": False, "message": "Chi Admin moi duoc them nguon IPTV!"}, status=403)
    try:
        body = await request.json()
    except Exception:
        body = None
    if not isinstance(body, dict):
        return web.json_response({"success": False, "message": "Du lieu JSON khong hop le!"}, status=400)
    name = (body.get("name") or "").strip() or "Nguon IPTV"
    url = (body.get("url") or "").strip()
    if not url or not await _iptv_is_safe_url_async(url):
        return web.json_response({"success": False, "message": "URL M3U khong hop le hoac bi chan bao mat!"}, status=400)
    srcs = _ensure_iptv_sources()
    def _norm_m3u_url(u: str) -> str:
        return (u or "").strip().rstrip("/").lower()
    dup_src = next((s for s in srcs if _norm_m3u_url(s.get("url")) == _norm_m3u_url(url)), None)
    if dup_src:
        dname = dup_src.get("name") or "Nguon da co"
        return web.json_response({"success": False, "message": f"Link M3U nay da ton tai trong nguon \"{dname}\"!"}, status=400)
    sid = f"iptv_{int(time.time() * 1000)}"
    srcs.append({"id": sid, "name": name, "url": url, "enabled": True})
    save_state()
    _IPTV_CACHE["ts"] = 0.0
    _iptv_trigger_bg_scan(force_playlist=True)
    return web.json_response({"success": True, "sources": srcs})


async def handle_iptv_sources_delete(request):
    is_admin, _ = get_req_auth(request)
    if not is_admin:
        return web.json_response({"success": False, "message": "Chi Admin moi duoc xoa nguon IPTV!"}, status=403)
    sid = request.query.get("id", "").strip()
    if not sid:
        try:
            body = await request.json()
            sid = (body.get("id") or "").strip()
        except Exception:
            pass
    srcs = _ensure_iptv_sources()
    new_srcs = [s for s in srcs if s.get("id") != sid]
    STATE["iptv_sources"] = new_srcs
    _IPTV_SRC_CACHE.pop(sid, None)
    save_state()
    _IPTV_CACHE["ts"] = 0.0
    return web.json_response({"success": True, "sources": new_srcs})



def _ensure_iptv_meta(bucket):
    m = bucket.get("iptv_meta")
    if not isinstance(m, dict):
        m = {}
    if not isinstance(m.get("custom_groups"), list):
        m["custom_groups"] = []
    if not isinstance(m.get("deleted_groups"), list):
        m["deleted_groups"] = []
    if not isinstance(m.get("channel_order"), list):
        m["channel_order"] = []
    if not isinstance(m.get("group_renames"), dict):
        m["group_renames"] = {}
    if not isinstance(m.get("channel_overrides"), dict):
        m["channel_overrides"] = {}
    bucket["iptv_meta"] = m
    return m


async def handle_iptv_channels(request):
    is_admin, user_key = get_req_auth(request)
    bucket = get_user_bucket(is_admin, user_key)
    tv_view_mode = bucket.get("tv_view_mode", "grid")
    if tv_view_mode not in ("grid", "list"):
        tv_view_mode = "grid"
    force = request.query.get("refresh") == "1"
    raw_channels = await _fetch_iptv_channels(force=force)
    meta = _ensure_iptv_meta(bucket)
    renames = meta["group_renames"]
    overrides = meta["channel_overrides"]
    deleted = set(meta["deleted_groups"])
    custom_groups = [g for g in meta["custom_groups"] if isinstance(g, str) and g.strip()]
    out = []
    for c in raw_channels:
        orig_name = c.get("name") or "Kenh TV"
        orig_group = c.get("group") or ""
        ov = overrides.get(c.get("url", "")) or {}
        eff_name = (ov.get("name") or "").strip() or orig_name
        if "group" in ov:
            eff_group = (ov.get("group") or "").strip()
        else:
            if orig_group in deleted:
                eff_group = ""
            else:
                mapped = (renames.get(orig_group) or "").strip() or orig_group
                eff_group = "" if mapped in deleted else mapped
        nc = dict(c)
        nc["orig_name"] = orig_name
        nc["orig_group"] = orig_group
        nc["name"] = eff_name
        nc["group"] = eff_group
        out.append(nc)
    ch_order = meta.get("channel_order") or []
    if ch_order:
        ord_map = {u: i for i, u in enumerate(ch_order)}
        out.sort(key=lambda c: ord_map.get(c.get("url") or "", 10**9))
    non_empty_groups = {c["group"] for c in out if c["group"]}
    other_groups = sorted(non_empty_groups - set(custom_groups))
    groups = custom_groups + other_groups
    resp_obj = {
        "success": True,
        "channels": out,
        "groups": groups,
        "meta": meta,
        "tv_view_mode": tv_view_mode,
    }
    want_gz = "gzip" in (request.headers.get("Accept-Encoding") or "").lower()
    def _encode_resp():
        raw = json.dumps(resp_obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if want_gz:
            import gzip as _gz
            return _gz.compress(raw, compresslevel=4)
        return raw
    body = await asyncio.to_thread(_encode_resp)
    hdrs = {"Content-Encoding": "gzip", "Vary": "Accept-Encoding"} if want_gz else {}
    return web.Response(body=body, content_type="application/json", charset="utf-8", headers=hdrs)


async def handle_iptv_prefs_post(request):
    is_admin, user_key = get_req_auth(request)
    bucket = get_user_bucket(is_admin, user_key)
    try:
        body = await request.json()
    except Exception:
        body = None
    if not isinstance(body, dict):
        return web.json_response({"success": False, "message": "Du lieu JSON khong hop le"}, status=400)
    vm = (body.get("tv_view_mode") or "").strip()
    if vm in ("grid", "list"):
        bucket["tv_view_mode"] = vm
        save_state()
    return web.json_response({"success": True, "tv_view_mode": bucket.get("tv_view_mode", "grid")})


async def handle_iptv_meta_post(request):
    is_admin, user_key = get_req_auth(request)
    bucket = get_user_bucket(is_admin, user_key)
    try:
        body = await request.json()
    except Exception:
        body = None
    if not isinstance(body, dict):
        return web.json_response({"success": False, "message": "Du lieu JSON khong hop le"}, status=400)
    action = (body.get("action") or "").strip()
    meta = _ensure_iptv_meta(bucket)
    if action == "create_group":
        name = (body.get("name") or "").strip()[:60]
        if not name:
            return web.json_response({"success": False, "message": "Ten nhom khong duoc trong"}, status=400)
        if name in meta["deleted_groups"]:
            meta["deleted_groups"] = [g for g in meta["deleted_groups"] if g != name]
        if name not in meta["custom_groups"]:
            meta["custom_groups"].append(name)
    elif action == "delete_group":
        name = (body.get("name") or "").strip()
        if not name:
            return web.json_response({"success": False, "message": "Thieu ten nhom"}, status=400)
        meta["custom_groups"] = [g for g in meta["custom_groups"] if g != name]
        matched_origs = [k for k, v in list(meta["group_renames"].items()) if v == name]
        for k in matched_origs:
            meta["group_renames"].pop(k, None)
            if k not in meta["deleted_groups"]:
                meta["deleted_groups"].append(k)
        if name not in meta["deleted_groups"]:
            meta["deleted_groups"].append(name)
        for u, ov in list(meta["channel_overrides"].items()):
            if isinstance(ov, dict) and ov.get("group") == name:
                ov["group"] = ""
    elif action == "restore_groups":
        meta["deleted_groups"] = []
    elif action == "reset_all":
        bucket["iptv_meta"] = {
            "custom_groups": [],
            "deleted_groups": [],
            "group_renames": {},
            "channel_overrides": {}, "channel_order": [],
        }
        meta = bucket["iptv_meta"]
    elif action == "rename_group":
        cur_name = (body.get("orig") or "").strip()
        new_name = (body.get("new_name") or "").strip()[:60]
        if not cur_name:
            return web.json_response({"success": False, "message": "Thieu ten nhom"}, status=400)
        if cur_name in meta["custom_groups"]:
            if new_name:
                meta["custom_groups"] = [new_name if g == cur_name else g for g in meta["custom_groups"]]
                for u, ov in list(meta["channel_overrides"].items()):
                    if isinstance(ov, dict) and ov.get("group") == cur_name:
                        ov["group"] = new_name
        else:
            mapped_origs = [k for k, v in list(meta["group_renames"].items()) if v == cur_name]
            targets = mapped_origs if mapped_origs else [cur_name]
            for k in targets:
                if new_name:
                    meta["group_renames"][k] = new_name
                else:
                    meta["group_renames"].pop(k, None)
            if new_name:
                for u, ov in list(meta["channel_overrides"].items()):
                    if isinstance(ov, dict) and ov.get("group") == cur_name:
                        ov["group"] = new_name
    elif action == "edit_channel":
        url = (body.get("url") or "").strip()
        name = (body.get("name") or "").strip()[:120]
        if not url:
            return web.json_response({"success": False, "message": "Thieu URL kenh"}, status=400)
        ov = dict(meta["channel_overrides"].get(url) or {})
        if name:
            ov["name"] = name
        else:
            ov.pop("name", None)
        if "group" in body:
            ov["group"] = (body.get("group") or "").strip()[:60]
        if ov:
            meta["channel_overrides"][url] = ov
        else:
            meta["channel_overrides"].pop(url, None)
    elif action == "reset_channel":
        url = (body.get("url") or "").strip()
        ov = meta["channel_overrides"].get(url)
        if isinstance(ov, dict):
            ov.pop("name", None)
            if not ov:
                meta["channel_overrides"].pop(url, None)
    elif action == "reorder_channels":
        order = body.get("order")
        if not isinstance(order, list):
            return web.json_response({"success": False, "message": "Danh sach sap xep khong hop le"}, status=400)
        cleaned = []
        seen_o = set()
        for u in order[:600]:
            su = str(u or "").strip()
            if su and su not in seen_o:
                seen_o.add(su)
                cleaned.append(su)
        meta["channel_order"] = cleaned
    else:
        return web.json_response({"success": False, "message": "Action khong hop le"}, status=400)
    save_state()
    return web.json_response({"success": True, "meta": meta})

async def handle_iptv_proxy(request):
    raw_url = (request.query.get("url") or "").strip()
    if not raw_url or not await _iptv_is_safe_url_async(raw_url):
        return web.Response(status=400, text="Invalid or blocked IPTV URL")
    ua = (request.query.get("ua") or "").strip() or "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36"
    ref = (request.query.get("ref") or "").strip()
    headers = {"User-Agent": ua}
    if ref:
        headers["Referer"] = ref
    timeout = ClientTimeout(total=None, sock_connect=10, sock_read=25)
    try:
        async with ClientSession(timeout=timeout) as sess:
            up, final_url = await _iptv_safe_get(sess, raw_url, headers=headers, max_hops=4)
            async with up:
                if up.status >= 400:
                    return web.Response(status=up.status, text=f"Upstream error {up.status}")
                ctype = (up.headers.get("Content-Type") or "").lower()
                is_m3u8 = ("mpegurl" in ctype) or final_url.split("?", 1)[0].lower().endswith((".m3u8", ".m3u"))
                if is_m3u8:
                    text = await _iptv_read_text_limited(up, 2 * 1024 * 1024)
                    out_lines = []
                    extra_q = ""
                    if request.query.get("ua"):
                        extra_q += "&ua=" + _iptv_urlparse.quote(request.query.get("ua"), safe="")
                    if ref:
                        extra_q += "&ref=" + _iptv_urlparse.quote(ref, safe="")
                    for ln in text.splitlines():
                        s = ln.strip()
                        if not s:
                            out_lines.append("")
                            continue
                        if s.startswith("#"):
                            if 'URI="' in s:
                                def _rw_uri(m):
                                    abs_u = _iptv_urlparse.urljoin(final_url, m.group(1))
                                    return 'URI="proxy?url=' + _iptv_urlparse.quote(abs_u, safe="") + extra_q + '"'
                                s = re.sub(r'URI="([^"]+)"', _rw_uri, s)
                            out_lines.append(s)
                        else:
                            abs_u = _iptv_urlparse.urljoin(final_url, s)
                            out_lines.append("proxy?url=" + _iptv_urlparse.quote(abs_u, safe="") + extra_q)
                    return web.Response(
                        text="\n".join(out_lines),
                        content_type="application/vnd.apple.mpegurl",
                        headers={"Cache-Control": "no-cache", "Access-Control-Allow-Origin": "*"},
                    )
                resp = web.StreamResponse(
                    status=200,
                    headers={
                        "Content-Type": up.headers.get("Content-Type") or "video/mp2t",
                        "Cache-Control": "no-cache",
                        "Access-Control-Allow-Origin": "*",
                    },
                )
                await resp.prepare(request)
                async for chunk in up.content.iter_chunked(65536):
                    await resp.write(chunk)
                await resp.write_eof()
                return resp
    except (ConnectionResetError, asyncio.CancelledError):
        return web.Response(status=499)
    except Exception as e:
        return web.Response(status=502, text=f"IPTV proxy error: {e}")

app.router.add_route("OPTIONS", "/cast-stream/{tok}/{fname}", handle_cast_stream_options)
app.router.add_get("/api/iptv/sources", handle_iptv_sources_get)
app.router.add_post("/api/iptv/sources", handle_iptv_sources_post)
app.router.add_delete("/api/iptv/sources", handle_iptv_sources_delete)
app.router.add_post("/api/iptv/sources/manage", handle_iptv_sources_manage)
app.router.add_get("/api/iptv/source_channels", handle_iptv_source_channels)
app.router.add_post("/api/iptv/check", handle_iptv_check_source)
app.router.add_post("/api/iptv/report_status", handle_iptv_report_status)
app.router.add_get("/api/iptv/channels", handle_iptv_channels)
app.router.add_post("/api/iptv/meta", handle_iptv_meta_post)
app.router.add_post("/api/iptv/prefs", handle_iptv_prefs_post)
app.router.add_get("/stream/iptv/proxy", handle_iptv_proxy)


if __name__ == "__main__":
    print(f"[TBV Media v2.6.0] Mode={'HA_ADDON' if IS_HA_ADDON else 'STANDALONE'} Port={PORT} Data={DATA_DIR}", flush=True)
    app.on_startup.append(on_startup_iptv)
    app.on_cleanup.append(on_cleanup_iptv)
    web.run_app(app, host="0.0.0.0", port=PORT)
