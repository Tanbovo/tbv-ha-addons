#!/usr/bin/env python3
import asyncio
import json
import os
import re
import shutil
import time
import urllib.parse
from aiohttp import web, ClientSession, ClientTimeout

DATA_DIR = "/data"
OPTIONS_FILE = os.path.join(DATA_DIR, "options.json")
STATE_FILE = os.path.join(DATA_DIR, "tbv_music_state.json")
PORT = 8099
SUPERVISOR_TOKEN = os.environ.get("SUPERVISOR_TOKEN", "")

FEED_CATEGORIES = {
    "trending": "nhạc việt thịnh hành mới nhất official mv",
    "music": "nhạc trẻ việt nam hay nhất official music video",
    "bolero": "nhạc vàng bolero hay nhất chọn lọc hải ngoại",
    "remix": "nhạc trẻ remix nonstop vinahouse bass cực mạnh",
    "entertainment": "giải trí gameshow hài việt nam mới nhất",
    "news": "tin tức thời sự việt nam hôm nay vtv",
    "tech": "công nghệ điện tử nhà thông minh việt nam",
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
        "lan_ip": "10.0.1.11",
        "mpd_35_host": "10.0.1.10",
        "mpd_35_port": 6600,
        "mpd_bt_host": "d4261985-bluetooth-audio-manager",
        "mpd_bt_port": 6600,
        "audio_bitrate": "192k",
        "smb_host": "10.0.1.13",
        "smb_share": "Nas",
        "smb_subfolder": "NHAC",
        "smb_user": "tanbovo",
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

def load_state():
    base = {
        "current": None,
        "queue": [],
        "current_index": -1,
        "favorites": [],
        "history": [],
        "selected_target": "mpd_bt",
        "hidden_targets": [],
        "sleep_until": 0,
    }
    try:
        if os.path.isfile(STATE_FILE):
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                saved = json.load(f)
                base.update(saved)
    except Exception:
        pass
    return base

STATE = load_state()

def save_state():
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = STATE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(STATE, f, ensure_ascii=False, indent=2)
        os.replace(tmp, STATE_FILE)
    except Exception:
        pass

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
    if target_id == "mpd_35":
        return OPTIONS["mpd_35_host"], int(OPTIONS["mpd_35_port"])
    if target_id == "mpd_bt":
        return OPTIONS["mpd_bt_host"], int(OPTIONS["mpd_bt_port"])
    return None

async def ha_api(method, path, payload=None):
    if not SUPERVISOR_TOKEN:
        return None
    url = f"http://supervisor/core/api{path}"
    headers = {"Authorization": f"Bearer {SUPERVISOR_TOKEN}", "Content-Type": "application/json"}
    timeout = ClientTimeout(total=8)
    async with ClientSession(timeout=timeout) as sess:
        async with sess.request(method, url, headers=headers, json=payload) as resp:
            if resp.status >= 400:
                return None
            return await resp.json()

async def detect_lan_ip():
    ip = str(OPTIONS.get("lan_ip") or "").strip()
    if ip:
        return ip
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
    return "10.0.1.11"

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
    stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=30)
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
    stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=25)
    lines = [l.strip() for l in stdout.decode("utf-8", errors="ignore").splitlines() if l.strip().startswith("http")]
    if not lines:
        raise RuntimeError(stderr.decode("utf-8", errors="ignore").strip() or "Không lấy được luồng YouTube")
    STREAM_CACHE[key] = (lines[0], now)
    return lines[0]

AUDIO_EXTS = (".mp3", ".flac", ".wav", ".m4a", ".aac", ".ogg", ".opus", ".wma")

def get_effective_smb():
    ov = STATE.get("smb") if isinstance(STATE.get("smb"), dict) else {}
    return {
        "host": str(ov.get("host") if ov.get("host") is not None else OPTIONS.get("smb_host") or "10.0.1.13").strip(),
        "share": str(ov.get("share") if ov.get("share") is not None else OPTIONS.get("smb_share") or "Nas").strip().strip("/\\"),
        "subfolder": str(ov.get("subfolder") if ov.get("subfolder") is not None else OPTIONS.get("smb_subfolder") or "NHAC").strip().strip("/\\"),
        "user": str(ov.get("user") if ov.get("user") is not None else OPTIONS.get("smb_user") or "tanbovo").strip(),
        "pass": str(ov.get("pass") if ov.get("pass") is not None else OPTIONS.get("smb_pass") or ""),
    }

def _smb_root_path():
    c = get_effective_smb()
    if not c["host"] or not c["share"]:
        raise RuntimeError("Chưa nhập địa chỉ IP hoặc tên Share của NAS!")
    parts = [f"\\\\{c['host']}\\{c['share']}"]
    if c["subfolder"]:
        parts.append(c["subfolder"].replace("/", "\\"))
    return "\\".join(parts)

def _smb_safe_join(rel_path):
    base = _smb_root_path()
    clean = str(rel_path or "").replace("\\", "/").strip("/")
    segs = [s for s in clean.split("/") if s and s not in (".", "..")]
    if not segs:
        return base, ""
    return base + "\\" + "\\".join(segs), "/".join(segs)

def _smb_register(reset=False):
    import smbclient
    c = get_effective_smb()
    if reset:
        try:
            smbclient.reset_connection_cache()
        except Exception:
            pass
    smbclient.register_session(c["host"], username=c["user"] or None, password=c["pass"] or None)
    return smbclient

def _smb_list_sync(rel_path):
    smbclient = _smb_register()
    full_path, norm_rel = _smb_safe_join(rel_path)
    folders = []
    tracks = []
    for entry in smbclient.scandir(full_path):
        name = entry.name
        if name.startswith(".") or name in ("@eaDir", "lost+found"):
            continue
        child_rel = f"{norm_rel}/{name}" if norm_rel else name
        if entry.is_dir():
            folders.append({"name": name, "path": child_rel})
        elif entry.is_file() and name.lower().endswith(AUDIO_EXTS):
            stem = os.path.splitext(name)[0]
            ext = os.path.splitext(name)[1].upper().lstrip(".")
            tracks.append({
                "type": "nas",
                "id": child_rel,
                "title": stem,
                "channel": f"NAS • {ext}" + (f" • {norm_rel}" if norm_rel else ""),
                "duration": 0,
                "thumb": "",
            })
    folders.sort(key=lambda x: x["name"].lower())
    tracks.sort(key=lambda x: x["title"].lower())
    return {"path": norm_rel, "folders": folders, "tracks": tracks}

def item_stream_url(lan_ip, item, video=False):
    if item.get("type") == "radio":
        return f"http://{lan_ip}:{PORT}/stream/radio/{urllib.parse.quote(item['id'])}.mp3"
    if item.get("type") == "nas":
        return f"http://{lan_ip}:{PORT}/stream/nas.mp3?path={urllib.parse.quote(item['id'])}"
    vid = urllib.parse.quote(item["id"])
    if video:
        return f"http://{lan_ip}:{PORT}/stream/video/{vid}.mp4"
    return f"http://{lan_ip}:{PORT}/stream/audio/{vid}.mp3"

def expand_targets(target):
    if target == "mpd_both":
        return ["mpd_bt", "mpd_35"]
    return [target] if target else []

async def play_item_on_target(target, item, video=False):
    if target == "mpd_both":
        results = await asyncio.gather(
            play_item_on_target("mpd_bt", item, video=False),
            play_item_on_target("mpd_35", item, video=False),
            return_exceptions=True
        )
        ok_res = next((r for r in results if isinstance(r, dict) and r.get("ok")), None)
        if not ok_res:
            raise RuntimeError("Không phát được trên cả 2 loa!")
        return ok_res
    lan_ip = await detect_lan_ip()
    stream_url = item_stream_url(lan_ip, item, video=video)
    mpd = get_mpd_endpoint(target)
    if mpd:
        host, port = mpd
        safe_url = stream_url.replace('"', '\\"')
        await mpd_command(host, port, ["clear", f'add "{safe_url}"', "play 0"])
        return {"ok": True, "stream_url": stream_url}
    if target.startswith("ha:"):
        entity_id = target[3:]
        mtype = "video/mp4" if video else "audio/mpeg"
        await ha_api("POST", "/services/media_player/play_media", {
            "entity_id": entity_id,
            "media_content_id": stream_url,
            "media_content_type": mtype,
        })
        return {"ok": True, "stream_url": stream_url}
    return {"ok": True, "stream_url": stream_url, "browser": True}

async def control_target(target, action, volume=None):
    if target == "mpd_both":
        await asyncio.gather(
            control_target("mpd_bt", action, volume=volume),
            control_target("mpd_35", action, volume=volume),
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
        return True
    if target.startswith("ha:"):
        entity_id = target[3:]
        if action == "pause":
            await ha_api("POST", "/services/media_player/media_pause", {"entity_id": entity_id})
        elif action == "resume":
            await ha_api("POST", "/services/media_player/media_play", {"entity_id": entity_id})
        elif action == "stop":
            await ha_api("POST", "/services/media_player/media_stop", {"entity_id": entity_id})
        elif action == "volume" and volume is not None:
            v = max(0.0, min(1.0, float(volume) / 100.0))
            await ha_api("POST", "/services/media_player/volume_set", {"entity_id": entity_id, "volume_level": v})
        return True
    return True

async def background_loop():
    last_state = None
    while True:
        await asyncio.sleep(3)
        try:
            su = float(STATE.get("sleep_until") or 0)
            if su > 0 and time.time() >= su:
                STATE["sleep_until"] = 0
                save_state()
                await control_target(STATE.get("selected_target", "mpd_bt"), "stop")
                last_state = "stop"
                continue
            target = STATE.get("selected_target", "mpd_bt")
            mpd = get_mpd_endpoint("mpd_35" if target == "mpd_both" else target)
            cur_item = STATE.get("current")
            if mpd and cur_item and cur_item.get("type") != "radio":
                st = await mpd_command(mpd[0], mpd[1], ["status"])
                cur_mpd_state = st.get("state")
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

async def handle_index(request):
    return web.FileResponse("/app/static/index.html")

async def handle_targets(request):
    all_targets = [
        {"id": "mpd_bt", "name": "🔵 Loa Bluetooth (BT Audio)", "kind": "mpd"},
        {"id": "mpd_35", "name": "🔊 Loa 3.5mm (Dell 7050)", "kind": "mpd"},
        {"id": "mpd_both", "name": "🎶 Cả 2 loa (BLE + 3.5mm)", "kind": "mpd_group"},
        {"id": "browser", "name": "📱 Thiết bị này (Trình duyệt)", "kind": "browser"},
    ]
    states = await ha_api("GET", "/states") or []
    for s in states:
        eid = s.get("entity_id", "")
        if eid.startswith("media_player.") and s.get("state") != "unavailable":
            fname = (s.get("attributes") or {}).get("friendly_name") or eid
            low_e = eid.lower()
            low_f = fname.lower()
            # Tự ẩn các thực thể MPD nội bộ trùng với 2 loa MPD gốc
            if any(k in low_e or k in low_f for k in ("music_player_home", "mpd_", "loa_3_5", "loa 3.5", "loa_ble", "loa ble")):
                continue
            short_id = eid.replace("media_player.", "")
            label = f"📺 {fname} ({short_id})"
            all_targets.append({"id": f"ha:{eid}", "name": label, "kind": "ha"})
    hidden = set(STATE.get("hidden_targets") or [])
    visible = [t for t in all_targets if t["id"] not in hidden]
    if not visible:
        visible = all_targets[:1]
    return web.json_response({
        "success": True,
        "targets": visible,
        "all_targets": all_targets,
        "hidden_targets": list(hidden),
        "selected": STATE.get("selected_target", "mpd_bt"),
    })

async def handle_targets_visibility(request):
    body = await request.json()
    hidden = body.get("hidden_targets")
    if isinstance(hidden, list):
        STATE["hidden_targets"] = [str(x) for x in hidden]
        save_state()
    return web.json_response({"success": True, "hidden_targets": STATE.get("hidden_targets", [])})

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
    limit = int(request.query.get("limit", "12") or 12)
    q = FEED_CATEGORIES.get(cat, FEED_CATEGORIES["trending"])
    try:
        items = await ytdlp_search(q, limit=limit)
        return web.json_response({"success": True, "cat": cat, "items": items})
    except Exception as e:
        return web.json_response({"success": False, "message": str(e)}, status=500)

async def handle_radio(request):
    return web.json_response({"success": True, "items": [{"type": "radio", **s} for s in RADIO_STATIONS]})

async def handle_state(request):
    target = STATE.get("selected_target", "mpd_bt")
    mpd_info = {}
    mpd = get_mpd_endpoint("mpd_35" if target == "mpd_both" else target)
    if mpd:
        try:
            mpd_info = await mpd_command(mpd[0], mpd[1], ["status"])
        except Exception:
            mpd_info = {"state": "offline"}
    cur = STATE.get("current")
    return web.json_response({
        "success": True,
        "selected_target": target,
        "current": cur,
        "current_index": -1,
        "queue": STATE["queue"],
        "favorites": STATE["favorites"],
        "sleep_until": STATE.get("sleep_until", 0),
        "mpd_state": mpd_info.get("state", ""),
        "elapsed": float(mpd_info.get("elapsed", 0) or 0),
        "volume": int(mpd_info.get("volume", 85)) if str(mpd_info.get("volume", "")).isdigit() else 85,
    })

async def handle_play(request):
    body = await request.json()
    item = body.get("item")
    target = body.get("target") or STATE.get("selected_target", "mpd_bt")
    mode = body.get("mode", "now")
    STATE["selected_target"] = target
    if not item or not item.get("id"):
        return web.json_response({"success": False, "message": "Thiếu thông tin bài hát"}, status=400)
    if mode == "queue":
        STATE["queue"].append(item)
        save_state()
        return web.json_response({"success": True, "message": "Đã thêm vào hàng chờ", "queue_len": len(STATE["queue"])})
    STATE["current"] = item
    save_state()
    try:
        res = await play_item_on_target(target, item, video=(mode == "video"))
        return web.json_response({"success": True, **res, "current": item})
    except Exception as e:
        return web.json_response({"success": False, "message": str(e)}, status=500)

async def handle_control(request):
    body = await request.json()
    action = body.get("action", "")
    prev_target = STATE.get("selected_target", "mpd_bt")
    target = body.get("target") or prev_target
    STATE["selected_target"] = target
    try:
        if action == "select_target":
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
            if STATE["queue"]:
                nxt = STATE["queue"].pop(0)
                STATE["current"] = nxt
                save_state()
                res = await play_item_on_target(target, nxt)
                return web.json_response({"success": True, **res})
            return web.json_response({"success": False, "message": "Hàng chờ đang trống"})
        if action == "prev":
            if STATE.get("current"):
                res = await play_item_on_target(target, STATE["current"])
                return web.json_response({"success": True, **res})
            return web.json_response({"success": False, "message": "Chưa có bài đang phát"})
        if action == "play_index":
            idx = int(body.get("index", 0))
            if 0 <= idx < len(STATE["queue"]):
                chosen = STATE["queue"].pop(idx)
                STATE["current"] = chosen
                save_state()
                res = await play_item_on_target(target, chosen)
                return web.json_response({"success": True, **res})
        if action == "remove_queue":
            idx = int(body.get("index", -1))
            if 0 <= idx < len(STATE["queue"]):
                STATE["queue"].pop(idx)
                save_state()
            return web.json_response({"success": True})
        if action == "clear_queue":
            STATE["queue"] = []
            save_state()
            return web.json_response({"success": True})
        if action == "toggle_fav":
            item = body.get("item")
            if item and item.get("id"):
                ex = [x for x in STATE["favorites"] if x.get("id") == item["id"]]
                if ex:
                    STATE["favorites"] = [x for x in STATE["favorites"] if x.get("id") != item["id"]]
                else:
                    STATE["favorites"].insert(0, item)
                save_state()
            return web.json_response({"success": True, "favorites": STATE["favorites"]})
        if action == "sleep":
            mins = int(body.get("minutes", 0))
            STATE["sleep_until"] = (time.time() + mins * 60) if mins > 0 else 0
            save_state()
            return web.json_response({"success": True, "sleep_until": STATE["sleep_until"]})
        await control_target(target, action, volume=body.get("volume"))
        return web.json_response({"success": True})
    except Exception as e:
        return web.json_response({"success": False, "message": str(e)}, status=500)

async def stream_ffmpeg_mp3(request, src_url):
    bitrate = str(OPTIONS.get("audio_bitrate") or "192k")
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5",
        "-i", src_url, "-vn", "-c:a", "libmp3lame", "-b:a", bitrate, "-ar", "44100", "-ac", "2",
        "-f", "mp3", "pipe:1",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
    )
    resp = web.StreamResponse(status=200, headers={"Content-Type": "audio/mpeg", "Cache-Control": "no-store"})
    await resp.prepare(request)
    try:
        while True:
            chunk = await proc.stdout.read(16384)
            if not chunk:
                break
            await resp.write(chunk)
    except (ConnectionResetError, asyncio.CancelledError):
        pass
    finally:
        try:
            proc.kill()
            await proc.wait()
        except Exception:
            pass
    return resp

async def handle_stream_audio(request):
    vid = request.match_info["vid"].replace(".mp3", "")
    try:
        src = await resolve_yt_url(vid, mode="audio")
        return await stream_ffmpeg_mp3(request, src)
    except Exception as e:
        return web.Response(status=502, text=str(e))

async def resolve_yt_video_info(vid, force_refresh=False):
    key = ("vid_info", vid)
    now = time.time()
    if not force_refresh:
        cached = STREAM_CACHE.get(key)
        if cached and (now - cached[1] < 1200):
            return cached[0]

    proc = await asyncio.create_subprocess_exec(
        "yt-dlp", "-J", "--no-warnings", "--no-playlist", f"https://www.youtube.com/watch?v={vid}",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)
    err_txt = stderr.decode("utf-8", errors="ignore").strip()
    out_txt = stdout.decode("utf-8", errors="ignore").strip()
    raw = None
    if out_txt:
        try:
            raw = json.loads(out_txt)
        except Exception:
            raw = None
    if not isinstance(raw, dict):
        raise RuntimeError(f"yt-dlp failed (rc={proc.returncode}): {err_txt[-260:] or 'empty json'}")

    formats = [f for f in (raw.get("formats") or []) if isinstance(f, dict) and str(f.get("url") or "").startswith("http")]
    base_hdrs = raw.get("http_headers") if isinstance(raw.get("http_headers"), dict) else {}

    def clean_h(h):
        d = {k: v for k, v in (h or base_hdrs).items() if k.lower() not in ("host", "accept-encoding", "range")}
        d["Accept-Encoding"] = "identity"
        return d

    # 1) Progressive HTTPS MP4 (both video + audio, NOT m3u8) -> works natively on iPhone, PC, Sony TV
    prog = []
    for f in formats:
        url = f.get("url") or ""
        proto = str(f.get("protocol") or "").lower()
        vc = str(f.get("vcodec") or "none").lower()
        ac = str(f.get("acodec") or "none").lower()
        if proto in ("https", "http") and ".m3u8" not in url and "manifest.googlevideo.com" not in url:
            if vc != "none" and ac != "none" and f.get("ext") == "mp4":
                h = int(f.get("height") or 0)
                prog.append((1 if vc.startswith("avc1") else 0, 1 if h <= 720 else 0, h, f))
    prog.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)

    # 2) Separate DASH H.264 video + AAC audio (fallback if no progressive MP4)
    v_only = []
    a_only = []
    hls_avc = []
    for f in formats:
        url = f.get("url") or ""
        proto = str(f.get("protocol") or "").lower()
        vc = str(f.get("vcodec") or "none").lower()
        ac = str(f.get("acodec") or "none").lower()
        h = int(f.get("height") or 0)
        if proto in ("https", "http") and ".m3u8" not in url:
            if vc.startswith("avc1") and ac == "none" and h <= 720:
                v_only.append((h, f))
            elif vc == "none" and (ac.startswith("mp4a") or f.get("ext") == "m4a"):
                a_only.append((float(f.get("abr") or 0), f))
        elif "m3u8" in proto or ".m3u8" in url:
            if vc.startswith("avc1") and h <= 720:
                hls_avc.append((1 if ac != "none" else 0, h, f))

    v_only.sort(key=lambda x: x[0], reverse=True)
    a_only.sort(key=lambda x: x[0], reverse=True)
    hls_avc.sort(key=lambda x: (x[0], x[1]), reverse=True)

    info = {
        "prog": {"url": prog[0][3]["url"], "headers": clean_h(prog[0][3].get("http_headers")), "fid": prog[0][3].get("format_id", "")} if prog else None,
        "dash_v": v_only[0][1]["url"] if v_only else None,
        "dash_a": a_only[0][1]["url"] if a_only else None,
        "hls": hls_avc[0][2]["url"] if hls_avc else (raw.get("url") if str(raw.get("url") or "").startswith("http") else None),
    }
    print(f"[TBV Music] Video {vid}: prog={info['prog']['fid'] if info['prog'] else 'NONE'}, dash={bool(info['dash_v'] and info['dash_a'])}, hls={bool(info['hls'])}, total_fmts={len(formats)}", flush=True)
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

async def _stream_video_ffmpeg(request, info, vid):
    if info.get("dash_v") and info.get("dash_a"):
        cmd = [
            "ffmpeg", "-i", info["dash_v"], "-i", info["dash_a"],
            "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "copy",
            "-movflags", "frag_keyframe+empty_moov+default_base_moof", "-f", "mp4", "pipe:1"
        ]
    elif info.get("hls"):
        cmd = [
            "ffmpeg", "-i", info["hls"],
            "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
            "-movflags", "frag_keyframe+empty_moov+default_base_moof", "-f", "mp4", "pipe:1"
        ]
    else:
        return web.Response(status=502, text="No playable video format")

    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    first_chunk = await proc.stdout.read(32768)
    if not first_chunk:
        err = (await proc.stderr.read()).decode("utf-8", errors="ignore")[-300:]
        print(f"[TBV Music] ffmpeg empty output ({vid}): {err}", flush=True)
        try:
            proc.kill()
            await proc.wait()
        except Exception:
            pass
        return web.Response(status=502, text="ffmpeg failed to produce video")

    headers = {"Content-Type": "video/mp4", "Cache-Control": "no-store", **_video_cors_headers()}
    resp = web.StreamResponse(status=200, headers=headers)
    await resp.prepare(request)
    try:
        await resp.write(first_chunk)
        while True:
            chunk = await proc.stdout.read(65536)
            if not chunk:
                break
            await resp.write(chunk)
    except (ConnectionResetError, asyncio.CancelledError):
        pass
    finally:
        try:
            proc.kill()
            await proc.wait()
        except Exception:
            pass
    return resp

async def handle_stream_video(request):
    vid = request.match_info["vid"].replace(".mp4", "")
    is_head = (request.method == "HEAD")
    try:
        info = await resolve_yt_video_info(vid)
    except Exception as e:
        print(f"[TBV Music] Video resolve error ({vid}): {e}", flush=True)
        return web.Response(status=502, text=str(e))

    # Tier 1: Direct progressive HTTPS MP4 with Range 206 (best for iPhone, PC, Sony TV)
    if info.get("prog"):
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
            timeout = ClientTimeout(total=None, sock_connect=15, sock_read=60)
            try:
                async with ClientSession(timeout=timeout) as sess:
                    async with sess.get(prog["url"], headers=req_headers) as upstream:
                        ctype = (upstream.headers.get("Content-Type") or "video/mp4").lower()
                        if upstream.status in (403, 410) and attempt == 0:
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
                            await resp.prepare(request)
                            try:
                                async for chunk in upstream.content.iter_chunked(65536):
                                    await resp.write(chunk)
                            except (ConnectionResetError, asyncio.CancelledError):
                                pass
                            return resp
                        print(f"[TBV Music] Progressive MP4 rejected ({upstream.status}, {ctype}) for {vid}", flush=True)
                        break
            except Exception as e:
                print(f"[TBV Music] Progressive relay error ({vid}): {e}", flush=True)
                break

    if is_head:
        return web.Response(status=200, headers={"Content-Type": "video/mp4", **_video_cors_headers()})
    return await _stream_video_ffmpeg(request, info, vid)


HLS_ROOT = "/tmp/tbv_hls"
HLS_JOBS = {}  # safe_vid -> {"proc": Process, "dir": str, "ts": float}

def _cleanup_old_hls(keep_vid=None):
    os.makedirs(HLS_ROOT, exist_ok=True)
    # Stop other running HLS ffmpeg processes to save CPU/bandwidth
    for k in list(HLS_JOBS.keys()):
        if k == keep_vid:
            continue
        job = HLS_JOBS.get(k)
        if job and job.get("proc") and job["proc"].returncode is None:
            try:
                job["proc"].kill()
            except Exception:
                pass
    # Keep at most 3 recent HLS folders in /tmp
    if len(HLS_JOBS) > 3:
        ordered = sorted(HLS_JOBS.items(), key=lambda kv: kv[1].get("ts", 0))
        for k, job in ordered[:-3]:
            if k == keep_vid:
                continue
            HLS_JOBS.pop(k, None)
            try:
                shutil.rmtree(job["dir"], ignore_errors=True)
            except Exception:
                pass

async def ensure_hls_stream(vid):
    safe_vid = re.sub(r"[^A-Za-z0-9_-]", "", vid)
    if not safe_vid:
        raise RuntimeError("Invalid video id")
    hls_dir = os.path.join(HLS_ROOT, safe_vid)
    m3u8_path = os.path.join(hls_dir, "index.m3u8")

    existing = HLS_JOBS.get(safe_vid)
    if existing and os.path.isfile(m3u8_path):
        existing["ts"] = time.time()
        return hls_dir, m3u8_path

    info = await resolve_yt_video_info(vid)
    _cleanup_old_hls(keep_vid=safe_vid)
    shutil.rmtree(hls_dir, ignore_errors=True)
    os.makedirs(hls_dir, exist_ok=True)

    seg_pat = os.path.join(hls_dir, "seg_%04d.ts")
    if info.get("dash_v") and info.get("dash_a"):
        cmd = [
            "ffmpeg", "-y", "-i", info["dash_v"], "-i", info["dash_a"],
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy", "-c:a", "copy",
            "-f", "hls", "-hls_time", "3", "-hls_list_size", "0",
            "-hls_playlist_type", "event", "-hls_flags", "temp_file",
            "-hls_segment_filename", seg_pat, m3u8_path
        ]
    elif info.get("hls"):
        cmd = [
            "ffmpeg", "-y", "-i", info["hls"],
            "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
            "-f", "hls", "-hls_time", "3", "-hls_list_size", "0",
            "-hls_playlist_type", "event", "-hls_flags", "temp_file",
            "-hls_segment_filename", seg_pat, m3u8_path
        ]
    else:
        raise RuntimeError("No HLS-compatible format available")

    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE
    )
    HLS_JOBS[safe_vid] = {"proc": proc, "dir": hls_dir, "ts": time.time()}

    # Wait up to 15s for the first segment to appear in index.m3u8
    for _ in range(75):
        if os.path.isfile(m3u8_path):
            try:
                with open(m3u8_path, "r", encoding="utf-8", errors="ignore") as f:
                    if ".ts" in f.read():
                        print(f"[TBV Music] HLS ready for {safe_vid}", flush=True)
                        return hls_dir, m3u8_path
            except Exception:
                pass
        if proc.returncode is not None:
            err = (await proc.stderr.read()).decode("utf-8", errors="ignore")[-300:]
            print(f"[TBV Music] HLS ffmpeg exited ({safe_vid}): {err}", flush=True)
            raise RuntimeError("HLS transcode failed")
        await asyncio.sleep(0.2)

    raise RuntimeError("HLS startup timeout")

async def handle_stream_hls_m3u8(request):
    vid = request.match_info["vid"]
    try:
        _, m3u8_path = await ensure_hls_stream(vid)
        with open(m3u8_path, "r", encoding="utf-8", errors="ignore") as f:
            body = f.read()
        return web.Response(
            text=body,
            headers={
                "Content-Type": "application/vnd.apple.mpegurl",
                "Cache-Control": "no-cache, no-store",
                **_video_cors_headers(),
            },
        )
    except Exception as e:
        print(f"[TBV Music] HLS m3u8 error ({vid}): {e}", flush=True)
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

async def handle_stream_radio(request):
    sid = request.match_info["sid"].replace(".mp3", "")
    st = next((x for x in RADIO_STATIONS if x["id"] == sid), None)
    if not st:
        return web.Response(status=404, text="Station not found")
    return await stream_ffmpeg_mp3(request, st["url"])

async def handle_nas_config_get(request):
    c = get_effective_smb()
    return web.json_response({
        "success": True,
        "host": c["host"],
        "share": c["share"],
        "subfolder": c["subfolder"],
        "user": c["user"],
        "has_pass": bool(c["pass"]),
    })

async def handle_nas_config_post(request):
    body = await request.json()
    prev = get_effective_smb()
    new_cfg = {
        "host": str(body.get("host", prev["host"])).strip(),
        "share": str(body.get("share", prev["share"])).strip().strip("/\\"),
        "subfolder": str(body.get("subfolder", prev["subfolder"])).strip().strip("/\\"),
        "user": str(body.get("user", prev["user"])).strip(),
        "pass": str(body["pass"]) if ("pass" in body and body["pass"] != "") else prev["pass"],
    }
    STATE["smb"] = new_cfg
    try:
        await asyncio.to_thread(_smb_register, True)
        data = await asyncio.to_thread(_smb_list_sync, "")
        save_state()
        return web.json_response({
            "success": True,
            "message": f"✅ Kết nối NAS OK! Thấy {len(data['folders'])} thư mục và {len(data['tracks'])} bài nhạc.",
            "data": data,
        })
    except Exception as e:
        return web.json_response({
            "success": False,
            "message": f"❌ Chưa kết nối được NAS: {e}",
        }, status=400)

async def handle_nas_list(request):
    rel = request.query.get("path", "")
    try:
        data = await asyncio.to_thread(_smb_list_sync, rel)
        return web.json_response({"success": True, **data})
    except Exception as e:
        return web.json_response({"success": False, "message": f"Không mở được thư mục NAS: {e}"}, status=500)

async def handle_nas_play_folder(request):
    body = await request.json()
    rel = body.get("path", "")
    target = body.get("target") or STATE.get("selected_target", "mpd_bt")
    STATE["selected_target"] = target
    try:
        data = await asyncio.to_thread(_smb_list_sync, rel)
        tracks = data.get("tracks") or []
        if not tracks:
            return web.json_response({"success": False, "message": "Thư mục này chưa có file nhạc nào!"}, status=400)
        STATE["current"] = tracks[0]
        STATE["queue"] = list(tracks[1:])
        save_state()
        res = await play_item_on_target(target, tracks[0], video=False)
        return web.json_response({"success": True, **res, "count": len(tracks), "current": tracks[0]})
    except Exception as e:
        return web.json_response({"success": False, "message": str(e)}, status=500)

async def handle_stream_nas(request):
    rel = request.query.get("path", "")
    if not rel:
        return web.Response(status=400, text="Missing path")
    if not rel.lower().endswith(AUDIO_EXTS):
        return web.Response(status=404, text="Not an audio file")
    try:
        smbclient = _smb_register(reset=False)
        full_path, _ = _smb_safe_join(rel)
    except Exception as e:
        print(f"[TBV Music] NAS register error: {e}", flush=True)
        return web.Response(status=500, text=str(e))

    try:
        fobj = await asyncio.to_thread(lambda: smbclient.open_file(full_path, mode="rb"))
    except Exception as e:
        print(f"[TBV Music] NAS open error ({rel}): {e}", flush=True)
        return web.Response(status=404, text="NAS file not found")

    is_mp3 = rel.lower().endswith(".mp3")
    resp = web.StreamResponse(status=200, headers={"Content-Type": "audio/mpeg", "Cache-Control": "no-store"})
    await resp.prepare(request)

    if is_mp3:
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

    # Non-MP3 (FLAC / WAV / M4A / OGG) -> transcode on-the-fly via ffmpeg to high-bitrate 320k MP3 for universal MPD/Cast/iOS playback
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
    except (ConnectionResetError, asyncio.CancelledError):
        pass
    finally:
        feeder.cancel()
        try:
            proc.kill()
            await proc.wait()
        except Exception:
            pass
    return resp

async def handle_update_ytdlp(request):
    try:
        proc = await asyncio.create_subprocess_exec(
            "pip", "install", "--no-cache-dir", "-U", "yt-dlp",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=120)
        ok = (proc.returncode == 0)
        return web.json_response({"success": ok, "message": "Đã cập nhật yt-dlp mới nhất!" if ok else stderr.decode(errors="ignore")[-300:]})
    except Exception as e:
        return web.json_response({"success": False, "message": str(e)}, status=500)

async def on_startup(app):
    app["bg_task"] = asyncio.create_task(background_loop())

async def on_cleanup(app):
    t = app.get("bg_task")
    if t:
        t.cancel()

app = web.Application()
app.on_startup.append(on_startup)
app.on_cleanup.append(on_cleanup)
app.router.add_get("/", handle_index)
app.router.add_get("/api/targets", handle_targets)
app.router.add_post("/api/targets/visibility", handle_targets_visibility)
app.router.add_get("/api/search", handle_search)
app.router.add_get("/api/feed", handle_feed)
app.router.add_get("/api/radio", handle_radio)
app.router.add_get("/api/state", handle_state)
app.router.add_post("/api/play", handle_play)
app.router.add_post("/api/control", handle_control)
app.router.add_post("/api/update-ytdlp", handle_update_ytdlp)
app.router.add_get("/stream/audio/{vid}", handle_stream_audio)
app.router.add_get("/stream/video/{vid}", handle_stream_video)
app.router.add_route("OPTIONS", "/stream/video/{vid}", handle_stream_video_options)
app.router.add_get("/stream/hls/{vid}/index.m3u8", handle_stream_hls_m3u8)
app.router.add_get("/stream/hls/{vid}/{seg}", handle_stream_hls_seg)
app.router.add_get("/stream/radio/{sid}", handle_stream_radio)
app.router.add_get("/api/nas/config", handle_nas_config_get)
app.router.add_post("/api/nas/config", handle_nas_config_post)
app.router.add_get("/api/nas/list", handle_nas_list)
app.router.add_post("/api/nas/play-folder", handle_nas_play_folder)
app.router.add_get("/stream/nas.mp3", handle_stream_nas)

if __name__ == "__main__":
    web.run_app(app, host="0.0.0.0", port=PORT)
