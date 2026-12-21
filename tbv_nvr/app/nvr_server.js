process.on('unhandledRejection', (err) => console.error('[NVR UnhandledRejection]', err));
/**
 * TBV NVR AI v3.0.2 — Hệ thống Camera NVR độc lập (Home Assistant Add-on & Standalone)
 * Chạy riêng tại 127.0.0.1:3033 (PM2: tbv-nvr), khóa bảo mật sau Admin Token của server.js
 * Hỗ trợ: go2rtc Live (HLS/MP4) + ffmpeg 24/7 (-c:v copy) + Ổ cứng tự xóa đè + Google Drive OAuth Device Flow + Telegram
 */
try { require('dotenv').config({ path: require('path').join(__dirname, '.env'), override: true }); } catch (_) {}
const http = require('http');
const https = require('https');
const fs = require('fs');
const path = require('path');
const os = require('os');
const net = require('net');
const dgram = require('dgram');
const crypto = require('crypto');
const { URL } = require('url');
const { spawn, execFile } = require('child_process');

const NVR_PORT = parseInt(process.env.NVR_PORT || '3033', 10);
const GO2RTC_HOST = '127.0.0.1';
const GO2RTC_API_PORT = parseInt(process.env.GO2RTC_API_PORT || '1984', 10);
const GO2RTC_RTSP_PORT = parseInt(process.env.GO2RTC_RTSP_PORT || '8554', 10);

const NVR_DATA_DIR = process.env.NVR_DATA_DIR || path.join(__dirname, 'nvr_data');
const NVR_BIND_HOST = process.env.NVR_BIND_HOST || '0.0.0.0';
const CONFIG_FILE = path.join(NVR_DATA_DIR, 'nvr_config.json');
const DRIVE_INDEX_FILE = path.join(NVR_DATA_DIR, 'drive_index.json');
const SMB_INDEX_FILE = path.join(NVR_DATA_DIR, 'smb_index.json');
const AUDIT_FILE = path.join(NVR_DATA_DIR, 'nvr_audit.json');
const AI_EVENTS_FILE = path.join(NVR_DATA_DIR, 'ai_events.json');
const AI_EVENTS_DIR = path.join(NVR_DATA_DIR, 'ai_events');
const AI_FACES_FILE = path.join(NVR_DATA_DIR, 'ai_faces.json');
const AI_FACES_DIR = path.join(NVR_DATA_DIR, 'ai_faces');
const AI_MODEL_PATH = path.join(NVR_DATA_DIR, 'models', 'yolov8n.onnx');
const AI_PYTHON_BIN = process.env.AI_PYTHON_BIN || '/usr/local/bin/python3';
const AI_WORKER_SCRIPT = path.join(__dirname, 'nvr_ai_worker.py');
const VAAPI_DEVICE = '/dev/dri/renderD128';
const STAGE_DISK_DIR = path.join(NVR_DATA_DIR, 'stage');
const UPLOAD_QUEUE_DIR = path.join(NVR_DATA_DIR, 'upload_queue');
const PLAY_CACHE_DIR = path.join(NVR_DATA_DIR, 'play_cache');
const EXPORT_DISK_DIR = path.join(NVR_DATA_DIR, 'exports');
const RAM_STAGE_BASE = '/dev/shm/tbv_nvr_stage';
const RAM_QUEUE_DIR = '/dev/shm/tbv_nvr_queue';
const RAM_PLAY_CACHE_DIR = '/dev/shm/tbv_nvr_play';
const RAM_EXPORT_DIR = '/dev/shm/tbv_nvr_exports';
function isShmLargeEnough(minMb = 256) {
    try {
        if (!fs.existsSync('/dev/shm')) return false;
        if (typeof fs.statfsSync === 'function') {
            const st = fs.statfsSync('/dev/shm');
            const totalMb = (Number(st.blocks || 0) * Number(st.bsize || 0)) / (1024 * 1024);
            return totalMb >= minMb;
        }
    } catch (_) {}
    return false;
}
const HLS_LIVE_DIR = isShmLargeEnough(256) ? '/dev/shm/tbv_nvr_hls' : path.join(NVR_DATA_DIR, 'hls_live');
const DEFAULT_LOCAL_REC_DIR = process.env.NVR_REC_DIR || '/media/tbv_nvr';
const ALLOWED_STORAGE_PREFIXES = ['/media/', '/share/', '/mnt/'];
function isAllowedLocalStoragePath(p) {
    const resolved = path.resolve(String(p || '').trim());
    return ALLOWED_STORAGE_PREFIXES.some(pre => resolved === pre.slice(0, -1) || resolved.startsWith(pre));
}

for (const d of [NVR_DATA_DIR, STAGE_DISK_DIR, UPLOAD_QUEUE_DIR, PLAY_CACHE_DIR, HLS_LIVE_DIR]) {
    if (!fs.existsSync(d)) fs.mkdirSync(d, { recursive: true, mode: 0o700 });
}
if (fs.existsSync('/dev/shm')) {
    for (const d of [RAM_STAGE_BASE, RAM_QUEUE_DIR, RAM_PLAY_CACHE_DIR]) {
        try { if (!fs.existsSync(d)) fs.mkdirSync(d, { recursive: true, mode: 0o700 }); } catch (_) {}
    }
}

function writeJsonAtomic(filePath, data, pretty = false, mode = 0o600) {
    const tmp = `${filePath}.tmp.${process.pid}.${Date.now()}`;
    const str = pretty ? JSON.stringify(data, null, 2) : JSON.stringify(data);
    fs.writeFileSync(tmp, str, { encoding: 'utf8', mode });
    fs.renameSync(tmp, filePath);
}

function getVnNowParts(ts = Date.now()) {
    const d = new Date(ts + 7 * 3600 * 1000);
    const pad = n => String(n).padStart(2, '0');
    const yyyy = d.getUTCFullYear();
    const hour = d.getUTCHours();
    const min = d.getUTCMinutes();
    const sec = d.getUTCSeconds();
    const mm = pad(d.getUTCMonth() + 1);
    const dd = pad(d.getUTCDate());
    const HH = pad(hour);
    const MM = pad(min);
    const SS = pad(sec);
    return {
        dateIso: `${yyyy}-${mm}-${dd}`,
        timeStr: `${HH}:${MM}:${SS}`,
        fullStr: `${HH}:${MM}:${SS} ${dd}/${mm}/${yyyy}`,
        hour,
        min,
        sec
    };
}

function sanitizeSlug(name, fallback = 'cam') {
    const clean = String(name || '')
        .normalize('NFD').replace(/[\u0300-\u036f]/g, '')
        .replace(/đ/g, 'd').replace(/Đ/g, 'D')
        .replace(/[^a-zA-Z0-9_-]+/g, '_')
        .replace(/^_+|_+$/g, '')
        .slice(0, 48);
    return clean || fallback;
}

// Giữ nguyên tên tiếng Việt có dấu đẹp mắt giống LiteNVR (chỉ lọc ký tự cấm hệ thống file)
function sanitizeFolderName(name, fallback = 'Camera') {
    const clean = String(name || '')
        .normalize('NFC')
        .replace(/[<>:"/\\|?*;!`$&\x00-\x1f]/g, ' ')
        .replace(/\s+/g, ' ')
        .trim()
        .replace(/^\.+|\.+$/g, '')
        .slice(0, 64);
    return clean || fallback;
}

// Chuẩn hóa không dấu + viết thường để khớp tự động "Sân Trước" == "Sân trước" == "San_truoc"
function normalizeCamKey(name) {
    return String(name || '')
        .normalize('NFD').replace(/[\u0300-\u036f]/g, '')
        .replace(/đ/g, 'd').replace(/Đ/g, 'D')
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, '');
}

// Đọc giờ chuẩn cho cả 2 định dạng file: YYYY-MM-DD_HH-MM-SS.mp4 (LiteNVR) và HH-MM-SS.mp4 (cũ)
function parseClipTime(fileName) {
    const fn = String(fileName || '');
    const m = fn.match(/(\d{2})-(\d{2})-(\d{2})\.mp4$/);
    if (m) {
        return {
            startSec: Number(m[1]) * 3600 + Number(m[2]) * 60 + Number(m[3]),
            timeLabel: `${m[1]}:${m[2]}:${m[3]}`
        };
    }
    return { startSec: 0, timeLabel: fn };
}

function safeDateStr(s) {
    const v = String(s || '').trim();
    return /^\d{4}-\d{2}-\d{2}$/.test(v) ? v : getVnNowParts().dateIso;
}

// =============================================================================
// 1. CẤU HÌNH, NHẬT KÝ & CHỈ MỤC GOOGLE DRIVE
// =============================================================================
function defaultSmbConfig() {
    return {
        host: '',
        port: 445,
        share: '',
        username: '',
        password: '',
        domain: 'WORKGROUP',
        subDir: 'TBV_NVR',
        cameraIds: [],
        concurrency: 3,
        maxDays: 0,
        maxGb: 400,
        minFreeGb: 100
    };
}

function defaultConfig() {
    return {
        cameras: [],
        storage: {
            mode: 'local', // 'off' | 'smb' | 'local'
            bufferMode: 'os_disk', // 'ram' (0 ghi ổ hệ thống) | 'external' (nháp trên ổ ngoài) | 'os_disk' (nháp ổ chính rồi xóa)
            localEnabled: false,
            localPath: DEFAULT_LOCAL_REC_DIR,
            segmentSeconds: 60,
            maxDays: 30,
            maxGb: 400,
            minFreeGb: 20,
            maxDiskPercent: 85,
            smb: defaultSmbConfig()
        },
        gdrive: {
            enabled: false,
            clientId: '',
            clientSecret: '',
            refreshToken: '',
            rootFolderName: 'TBV_NVR',
            rootFolderId: '',
            cameraIds: [],
            maxGb: 2000,
            minFreeMb: 2000,
            concurrency: 4,
            speedLimitMbps: 0
        },
        notify: {
            telegramEnabled: false,
            botToken: '',
            chatId: '',
            alertOffline: true,
            offlineDelaySec: 60,
            alertDisk: true,
            diskWarnPct: 85,
            diskCritPct: 95
        },
        ai: {
            enabled: false,
            cameraIds: [],
            detectPerson: true,
            detectBike: true,
            detectCar: true,
            detectPet: false,
            confidence: 50,
            cooldownSec: 45,
            intervalSec: 1.5,
            motionSensitivity: 'medium',
            telegramPhoto: true,
            scheduleMode: 'always',
            scheduleStart: '22:00',
            scheduleEnd: '06:00',
            maxEvents: 200,
            zoneEnabled: false,
            zones: {},
            faceEnabled: false,
            faceAlertStrangerOnly: false,
            faceThreshold: 38,
            loiteringEnabled: false,
            loiteringSec: 30
        }
    };
}

function loadConfig() {
    const def = defaultConfig();
    if (!fs.existsSync(CONFIG_FILE)) {
        writeJsonAtomic(CONFIG_FILE, def, true, 0o600);
        return def;
    }
    try {
        const raw = JSON.parse(fs.readFileSync(CONFIG_FILE, 'utf8'));
        const stMerged = {
            ...def.storage,
            ...(raw.storage || {}),
            smb: { ...defaultSmbConfig(), ...((raw.storage && raw.storage.smb) || {}) }
        };
        if (!raw.storage || !raw.storage.mode) {
            stMerged.mode = stMerged.localEnabled ? 'local' : 'off';
        }
        stMerged.localEnabled = (stMerged.mode === 'local');
        if (!['ram', 'external', 'os_disk'].includes(stMerged.bufferMode)) {
            stMerged.bufferMode = 'os_disk';
        }
        return {
            cameras: Array.isArray(raw.cameras) ? raw.cameras : [],
            storage: stMerged,
            gdrive: { ...def.gdrive, ...(raw.gdrive || {}) },
            notify: { ...def.notify, ...(raw.notify || {}) },
            ai: { ...def.ai, ...(raw.ai || {}) }
        };
    } catch (e) {
        return def;
    }
}

let nvrConfig = loadConfig();
function saveConfig() {
    writeJsonAtomic(CONFIG_FILE, nvrConfig, true, 0o600);
}

let driveIndex = { files: [], stats: { uploadedCount: 0, uploadedBytes: 0, errorCount: 0, cleanedCount: 0 } };
function loadDriveIndex() {
    if (fs.existsSync(DRIVE_INDEX_FILE)) {
        try {
            const p = JSON.parse(fs.readFileSync(DRIVE_INDEX_FILE, 'utf8'));
            if (Array.isArray(p.files)) driveIndex.files = p.files;
            if (p.stats) driveIndex.stats = { ...driveIndex.stats, ...p.stats };
        } catch (e) {}
    }
}
loadDriveIndex();
let driveIndexDirty = false;
let driveIndexSaving = false;
function markDriveIndexDirty() { driveIndexDirty = true; }
async function flushDriveIndexAsync() {
    if (driveIndexSaving || !driveIndexDirty) return;
    driveIndexSaving = true;
    driveIndexDirty = false;
    const tmp = `${DRIVE_INDEX_FILE}.tmp.${process.pid}.${Date.now()}`;
    try {
        await fs.promises.writeFile(tmp, JSON.stringify(driveIndex), { encoding: 'utf8', mode: 0o600 });
        await fs.promises.rename(tmp, DRIVE_INDEX_FILE);
    } catch (e) {
        driveIndexDirty = true;
        try { fs.unlinkSync(tmp); } catch (_) {}
    } finally {
        driveIndexSaving = false;
    }
}
setInterval(() => { flushDriveIndexAsync(); }, 15000);

let smbIndex = { files: [], stats: { uploadedCount: 0, uploadedBytes: 0, errorCount: 0, cleanedCount: 0 } };
function loadSmbIndex() {
    if (fs.existsSync(SMB_INDEX_FILE)) {
        try {
            const p = JSON.parse(fs.readFileSync(SMB_INDEX_FILE, 'utf8'));
            if (Array.isArray(p.files)) smbIndex.files = p.files;
            if (p.stats) smbIndex.stats = { ...smbIndex.stats, ...p.stats };
        } catch (e) {}
    }
}
loadSmbIndex();
let smbIndexDirty = false;
let smbIndexSaving = false;
function markSmbIndexDirty() { smbIndexDirty = true; }
async function flushSmbIndexAsync() {
    if (smbIndexSaving || !smbIndexDirty) return;
    smbIndexSaving = true;
    smbIndexDirty = false;
    const tmp = `${SMB_INDEX_FILE}.tmp.${process.pid}.${Date.now()}`;
    try {
        await fs.promises.writeFile(tmp, JSON.stringify(smbIndex), { encoding: 'utf8', mode: 0o600 });
        await fs.promises.rename(tmp, SMB_INDEX_FILE);
    } catch (e) {
        smbIndexDirty = true;
        try { fs.unlinkSync(tmp); } catch (_) {}
    } finally {
        smbIndexSaving = false;
    }
}
setInterval(() => { flushSmbIndexAsync(); }, 15000);

// Thống kê & nhật ký ghi cho chế độ Gắn thẳng Ổ cứng (tương đồng với SMB & Drive)
const localStats = {
    savedCount: 0,
    savedBytes: 0,
    errorCount: 0,
    cleanedCount: 0,
    lastErr: '',
    lastScanTs: 0,
    lastCheckAt: ''
};
const localRecentLog = [];

function pushLocalRecentLog(entry) {
    const idx = localRecentLog.findIndex(x => x.camName === entry.camName && x.fileName === entry.fileName);
    if (idx !== -1) localRecentLog.splice(idx, 1);
    localRecentLog.unshift({
        ts: Date.now(),
        time: entry.time || getVnNowParts().fullStr,
        camName: entry.camName || 'Camera',
        fileName: entry.fileName || '',
        size: Number(entry.size || 0),
        status: entry.status || 'done',
        error: entry.error || ''
    });
    if (localRecentLog.length > 40) localRecentLog.length = 40;
}

let localStatsScanning = false;
async function refreshLocalStatsCache(force = false) {
    const base = nvrConfig.storage.localPath;
    if (!base || !fs.existsSync(base)) {
        if (force) {
            localStats.savedCount = 0;
            localStats.savedBytes = 0;
            localStats.lastScanTs = Date.now();
        }
        return;
    }
    if (localStatsScanning) return;
    if (!force && localStats.lastScanTs > 0 && (Date.now() - localStats.lastScanTs) < 15 * 60 * 1000) return;
    localStatsScanning = true;
    try {
        const all = await scanLocalRecordingsAllAsync();
        localStats.savedCount = all.length;
        localStats.savedBytes = all.reduce((a, b) => a + (Number(b.size) || 0), 0);
        localStats.lastScanTs = Date.now();
        if (localRecentLog.length === 0 || force) {
            const newest = [...all].sort((a, b) => (b.mtimeMs || 0) - (a.mtimeMs || 0)).slice(0, 25);
            localRecentLog.length = 0;
            for (const f of newest) {
                const matched = matchCameraByFolderName(f.camSlug);
                localRecentLog.push({
                    ts: f.mtimeMs || Date.now(),
                    time: getVnNowParts(f.mtimeMs || Date.now()).fullStr,
                    camName: matched ? matched.name : f.camSlug,
                    fileName: f.fileName,
                    size: Number(f.size || 0),
                    status: 'done',
                    error: ''
                });
            }
        }
    } catch (_) {
    } finally {
        localStatsScanning = false;
    }
}

let auditLogs = [];
try {
    if (fs.existsSync(AUDIT_FILE)) auditLogs = JSON.parse(fs.readFileSync(AUDIT_FILE, 'utf8'));
    if (!Array.isArray(auditLogs)) auditLogs = [];
} catch (e) { auditLogs = []; }

function addAudit(type, message, ip = '') {
    const vn = getVnNowParts();
    auditLogs.unshift({ ts: Date.now(), time: vn.fullStr, type, message, ip });
    if (auditLogs.length > 250) auditLogs = auditLogs.slice(0, 250);
    try { writeJsonAtomic(AUDIT_FILE, auditLogs, false, 0o600); } catch (e) {}
}

// =============================================================================
// 2. HÀM ĐỌC TÀI NGUYÊN HỆ THỐNG (CPU, RAM, Ổ ĐĨA) & TELEGRAM
// =============================================================================
let prevCpu = null;
let cachedCpuPct = 0;
function sampleCpu() {
    const cpus = os.cpus();
    let idle = 0, total = 0;
    for (const c of cpus) {
        idle += c.times.idle;
        total += c.times.user + c.times.nice + c.times.sys + c.times.irq + c.times.idle;
    }
    if (prevCpu && total > prevCpu.total) {
        const dIdle = idle - prevCpu.idle;
        const dTotal = total - prevCpu.total;
        cachedCpuPct = Math.max(0, Math.min(100, Math.round((1 - dIdle / dTotal) * 100)));
    }
    prevCpu = { idle, total };
}
sampleCpu();
setInterval(sampleCpu, 2000);

// Đo % tải GPU Intel HD Graphics 630 thực tế trong LXC (không cần cài thêm gói):
// Ưu tiên 1: Đọc trực tiếp bộ đếm nano-giây drm-engine-* trong /proc/<pid>/fdinfo của các tiến trình dùng /dev/dri
// Ưu tiên 2 (dự phòng): Đọc xung nhịp thực gt_act_freq_mhz / gt_max_freq_mhz từ sysfs Intel i915
let prevGpuEngines = null; // Map("clientId|engine" -> ns)
let prevGpuSampleTs = 0;
let cachedGpuPct = 0;
let cachedGpuFreqMhz = 0;

function readIntFileSync(fp) {
    try {
        const v = parseInt(fs.readFileSync(fp, 'utf8').trim(), 10);
        return Number.isFinite(v) ? v : null;
    } catch (_) { return null; }
}

function readIntelSysfsFreq() {
    const actPaths = [
        '/sys/class/drm/card0/gt_act_freq_mhz',
        '/sys/class/drm/card0/gt/gt0/rps_act_freq_mhz'
    ];
    const maxPaths = [
        '/sys/class/drm/card0/gt_max_freq_mhz',
        '/sys/class/drm/card0/gt/gt0/rps_max_freq_mhz',
        '/sys/class/drm/card0/gt_RP0_freq_mhz'
    ];
    let act = null, maxF = null;
    for (const p of actPaths) { act = readIntFileSync(p); if (act !== null) break; }
    for (const p of maxPaths) { maxF = readIntFileSync(p); if (maxF !== null) break; }
    return { act, maxF };
}

let _gpuSampling = false;
async function sampleGpu() {
    if (_gpuSampling) return;
    _gpuSampling = true;
    try {
        if (!fs.existsSync(VAAPI_DEVICE)) {
            cachedGpuPct = 0;
            cachedGpuFreqMhz = 0;
            return;
        }
        const now = Date.now();
        const curEngines = new Map();
        const seenClients = new Set();
        let sawFdinfoEngine = false;

        try {
            const pids = await fs.promises.readdir('/proc');
            for (const pid of pids) {
                if (!/^\d+$/.test(pid)) continue;
                let comm = '';
                try { comm = (await fs.promises.readFile(`/proc/${pid}/comm`, 'utf8')).trim(); } catch (_) { continue; }
                if (!/^(ffmpeg|go2rtc|python|python3|vainfo)$/i.test(comm)) continue;

                let fds = [];
                try { fds = await fs.promises.readdir(`/proc/${pid}/fd`); } catch (_) { continue; }
                for (const fd of fds) {
                    let target = '';
                    try { target = await fs.promises.readlink(`/proc/${pid}/fd/${fd}`); } catch (_) { continue; }
                    if (!target.startsWith('/dev/dri/')) continue;

                    let info = '';
                    try { info = await fs.promises.readFile(`/proc/${pid}/fdinfo/${fd}`, 'utf8'); } catch (_) { continue; }
                    const cidMatch = info.match(/^drm-client-id:\s*(\S+)/m);
                    const clientKey = cidMatch ? `${pid}:${cidMatch[1]}` : `${pid}:fd${fd}`;
                    if (seenClients.has(clientKey)) continue;
                    seenClients.add(clientKey);

                    const engRe = /^drm-engine-([a-zA-Z0-9_-]+):\s*(\d+)\s*ns/gm;
                    let m;
                    while ((m = engRe.exec(info)) !== null) {
                        sawFdinfoEngine = true;
                        const eng = m[1];
                        const ns = Number(m[2]);
                        if (Number.isFinite(ns)) {
                            curEngines.set(`${clientKey}|${eng}`, ns);
                        }
                    }
                }
            }
        } catch (_) {}

        const freq = readIntelSysfsFreq();
        if (freq.act !== null) cachedGpuFreqMhz = freq.act;

        if (prevGpuEngines && prevGpuSampleTs > 0 && now > prevGpuSampleTs) {
            const dtNs = (now - prevGpuSampleTs) * 1e6;
            const deltaByEng = {};
            let hasDelta = false;
            for (const [k, ns] of curEngines.entries()) {
                const prevNs = prevGpuEngines.get(k);
                if (prevNs !== undefined && ns >= prevNs) {
                    const eng = k.split('|')[1] || 'video';
                    deltaByEng[eng] = (deltaByEng[eng] || 0) + (ns - prevNs);
                    hasDelta = true;
                }
            }
            if (hasDelta) {
                let maxPct = 0;
                for (const d of Object.values(deltaByEng)) {
                    const pct = (d / dtNs) * 100;
                    if (pct > maxPct) maxPct = pct;
                }
                cachedGpuPct = Math.max(0, Math.min(100, Math.round(maxPct)));
            } else if (curEngines.size === 0 && !sawFdinfoEngine) {
                if (freq.act !== null && freq.maxF && freq.maxF > 0) {
                    cachedGpuPct = freq.act <= 0 ? 0 : Math.max(0, Math.min(100, Math.round((freq.act / freq.maxF) * 100)));
                } else {
                    cachedGpuPct = 0;
                }
            } else {
                cachedGpuPct = 0;
            }
        } else if (freq.act !== null && freq.maxF && freq.maxF > 0) {
            cachedGpuPct = freq.act <= 0 ? 0 : Math.max(0, Math.min(100, Math.round((freq.act / freq.maxF) * 100)));
        }

        prevGpuEngines = curEngines;
        prevGpuSampleTs = now;
    } finally {
        _gpuSampling = false;
    }
}
sampleGpu().catch(() => {});
setInterval(() => { sampleGpu().catch(() => {}); }, 8000);

function getDiskStatSync(targetPath) {
    try {
        let p = targetPath || NVR_DATA_DIR;
        while (p && !fs.existsSync(p)) {
            const parent = path.dirname(p);
            if (parent === p) break;
            p = parent;
        }
        if (typeof fs.statfsSync === 'function') {
            const st = fs.statfsSync(p);
            const total = st.blocks * st.bsize;
            const free = st.bavail * st.bsize;
            const used = Math.max(0, total - free);
            const percent = total > 0 ? Math.round((used / total) * 1000) / 10 : 0;
            return { ok: true, path: p, totalBytes: total, usedBytes: used, freeBytes: free, percent };
        }
    } catch (e) {}
    return { ok: false, path: targetPath, totalBytes: 0, usedBytes: 0, freeBytes: 0, percent: 0 };
}

function sendTelegramAlert(text) {
    const n = nvrConfig.notify || {};
    const token = String(n.botToken || process.env.TELEGRAM_BOT_TOKEN || '').trim();
    const chatId = String(n.chatId || process.env.TELEGRAM_CHAT_ID || '').trim();
    if (!token || !chatId) return Promise.resolve({ ok: false, message: 'Chưa cấu hình Bot Token hoặc Chat ID!' });
    const body = Buffer.from(JSON.stringify({ chat_id: chatId, text: String(text), disable_web_page_preview: true }), 'utf8');
    return new Promise((resolve) => {
        const req = https.request({
            hostname: 'api.telegram.org',
            path: `/bot${token}/sendMessage`,
            method: 'POST',
            timeout: 8000,
            headers: { 'Content-Type': 'application/json', 'Content-Length': body.length }
        }, (res) => {
            let raw = '';
            res.on('data', c => { raw += c; });
            res.on('end', () => {
                try { resolve(JSON.parse(raw || '{}')); } catch (_) { resolve({ ok: false }); }
            });
        });
        req.on('timeout', () => { req.destroy(); resolve({ ok: false, message: 'Timeout' }); });
        req.on('error', (err) => resolve({ ok: false, message: err.message }));
        req.write(body);
        req.end();
    });
}

// Tăng tốc phần cứng GPU Intel VAAPI gắn cố định ở lõi server (luôn tự bật khi có /dev/dri/renderD128, độc lập với AI)
const vaapiLiveFallbackUntil = new Map(); // camId -> timestamp tạm lùi CPU nếu luồng live VAAPI lỗi
function isVaapiAvailable() {
    try { return fs.existsSync(VAAPI_DEVICE); } catch (_) { return false; }
}

function sendTelegramPhoto(imagePath, caption) {
    const n = nvrConfig.notify || {};
    const token = String(n.botToken || process.env.TELEGRAM_BOT_TOKEN || '').trim();
    const chatId = String(n.chatId || process.env.TELEGRAM_CHAT_ID || '').trim();
    if (!token || !chatId) return Promise.resolve({ ok: false, message: 'Chưa cấu hình Bot Token hoặc Chat ID!' });
    if (!imagePath || !fs.existsSync(imagePath)) return Promise.resolve({ ok: false, message: 'Không tìm thấy file ảnh!' });

    const boundary = '----TBVNvrForm' + crypto.randomBytes(8).toString('hex');
    const fileBuf = fs.readFileSync(imagePath);
    const fileName = path.basename(imagePath);

    const parts = [];
    const addField = (k, v) => {
        parts.push(Buffer.from(`--${boundary}\r\nContent-Disposition: form-data; name="${k}"\r\n\r\n${v}\r\n`, 'utf8'));
    };
    addField('chat_id', chatId);
    if (caption) addField('caption', String(caption).slice(0, 1000));
    parts.push(Buffer.from(`--${boundary}\r\nContent-Disposition: form-data; name="photo"; filename="${fileName}"\r\nContent-Type: image/jpeg\r\n\r\n`, 'utf8'));
    parts.push(fileBuf);
    parts.push(Buffer.from(`\r\n--${boundary}--\r\n`, 'utf8'));
    const body = Buffer.concat(parts);

    return new Promise((resolve) => {
        const req = https.request({
            hostname: 'api.telegram.org',
            path: `/bot${token}/sendPhoto`,
            method: 'POST',
            timeout: 15000,
            headers: {
                'Content-Type': `multipart/form-data; boundary=${boundary}`,
                'Content-Length': body.length
            }
        }, (res) => {
            let raw = '';
            res.on('data', c => { raw += c; });
            res.on('end', () => {
                try { resolve(JSON.parse(raw || '{}')); } catch (_) { resolve({ ok: false, raw }); }
            });
        });
        req.on('timeout', () => { req.destroy(); resolve({ ok: false, message: 'Timeout gửi ảnh Telegram' }); });
        req.on('error', (err) => resolve({ ok: false, message: err.message }));
        req.write(body);
        req.end();
    });
}

// =============================================================================
// 3. ĐỒNG BỘ LUỒNG RTSP SANG GO2RTC NỘI BỘ (127.0.0.1:1984)
// =============================================================================
function go2rtcRequest(method, apiPath) {
    return new Promise((resolve) => {
        const req = http.request({
            hostname: GO2RTC_HOST,
            port: GO2RTC_API_PORT,
            path: apiPath,
            method,
            timeout: 5000
        }, (res) => {
            let raw = '';
            res.on('data', c => { raw += c; });
            res.on('end', () => resolve({ ok: res.statusCode >= 200 && res.statusCode < 300, status: res.statusCode, body: raw }));
        });
        req.on('timeout', () => { req.destroy(); resolve({ ok: false, status: 504, body: '' }); });
        req.on('error', () => resolve({ ok: false, status: 502, body: '' }));
        req.end();
    });
}

async function syncCameraToGo2rtc(cam) {
    if (!cam || !cam.id || !cam.rtspMain) return;
    const mainKey = `${cam.id}_main`;
    const subKey = `${cam.id}_sub`;
    const h264Key = `${cam.id}_h264`;

    // 1. Luồng chính: chỉ mở 1 kết nối RTSP tới camera
    await go2rtcRequest('PUT', `/api/streams?name=${encodeURIComponent(mainKey)}&src=${encodeURIComponent(cam.rtspMain)}`);

    // 2. Luồng phụ xem Live nhẹ CPU (nếu có rtspSub riêng thì dùng, không thì chia sẻ từ main)
    const liveSrc = (cam.rtspSub && cam.rtspSub.trim())
        ? cam.rtspSub.trim()
        : `rtsp://${GO2RTC_HOST}:${GO2RTC_RTSP_PORT}/${mainKey}`;
    await go2rtcRequest('PUT', `/api/streams?name=${encodeURIComponent(subKey)}&src=${encodeURIComponent(liveSrc)}`);

    // 3. Luồng chuyển mã dự phòng H.264/AAC cho MP4 (ép keyframe nhanh & nhẹ CPU)
    const transSrc = `ffmpeg:rtsp://${GO2RTC_HOST}:${GO2RTC_RTSP_PORT}/${subKey}#video=h264#audio=aac#raw=-preset ultrafast -tune zerolatency -vf scale=-2:576 -g 25`;
    await go2rtcRequest('PUT', `/api/streams?name=${encodeURIComponent(h264Key)}&src=${encodeURIComponent(transSrc)}`);

    // Dò ngầm chuẩn nén của luồng phụ/chính qua go2rtc nội bộ (không mở thêm luồng tới cam)
    detectCameraCodecsAsync(cam);
}

async function removeCameraFromGo2rtc(camId) {
    stopLiveHls(camId);
    for (const suf of ['_main', '_sub', '_h264']) {
        await go2rtcRequest('DELETE', `/api/streams?src=${encodeURIComponent(camId + suf)}`);
    }
}

async function syncAllCamerasToGo2rtc() {
    for (const cam of nvrConfig.cameras) {
        if (cam.enabled !== false) await syncCameraToGo2rtc(cam);
    }
}

// Dò tự động chuẩn nén (H.264 / H.265) cho từng camera
const camCodecCache = {}; // { [camId]: { mainCodec, subCodec, probing } }
function detectCameraCodecsAsync(cam) {
    if (!cam || !cam.id) return;
    const entry = camCodecCache[cam.id] || { mainCodec: cam.codecMain || '', subCodec: cam.codecSub || '', probing: false };
    camCodecCache[cam.id] = entry;
    if (entry.probing) return;
    entry.probing = true;
    setTimeout(async () => {
        try {
            const subInfo = await probeRtspStream(`rtsp://${GO2RTC_HOST}:${GO2RTC_RTSP_PORT}/${cam.id}_sub`);
            if (subInfo && subInfo.ok && subInfo.videoCodec) {
                entry.subCodec = String(subInfo.videoCodec).toLowerCase();
            }
            if (cam.rtspSub && cam.rtspSub.trim()) {
                const mainInfo = await probeRtspStream(`rtsp://${GO2RTC_HOST}:${GO2RTC_RTSP_PORT}/${cam.id}_main`);
                if (mainInfo && mainInfo.ok && mainInfo.videoCodec) {
                    entry.mainCodec = String(mainInfo.videoCodec).toLowerCase();
                }
            } else {
                entry.mainCodec = entry.subCodec;
            }
            // Lưu kết quả vào cấu hình để lần khởi động sau nhận biết ngay
            const target = nvrConfig.cameras.find(c => c.id === cam.id);
            if (target && (target.codecMain !== entry.mainCodec || target.codecSub !== entry.subCodec)) {
                target.codecMain = entry.mainCodec;
                target.codecSub = entry.subCodec;
                saveConfig();
            }
        } catch (_) {}
        entry.probing = false;
    }, 1200);
}

// =============================================================================
// 3B. ĐỘNG CƠ LIVE HLS 1 GIÂY THEO YÊU CẦU (TỰ ĐỘNG CHUYỂN H.265 -> H.264 576p)
// =============================================================================
const liveHlsWorkers = {}; // { [camId]: { proc, dir, mode, lastAccess, startedAt, lastErr } }

function stopLiveHls(camId) {
    const w = liveHlsWorkers[camId];
    if (!w) return;
    w.stoppedByUs = true;
    delete liveHlsWorkers[camId];
    if (w.proc) {
        try { w.proc.kill('SIGTERM'); } catch (_) {}
        const p = w.proc;
        setTimeout(() => { try { p.kill('SIGKILL'); } catch (_) {} }, 1500);
    } else {
        try { fs.rmSync(w.dir, { recursive: true, force: true }); } catch (_) {}
    }
}

function getEffectiveSubCodec(cam) {
    return String(camCodecCache[cam.id]?.subCodec || cam.codecSub || '').toLowerCase();
}

async function ensureLiveHlsWorker(cam, forceTranscode = false) {
    let subCodec = getEffectiveSubCodec(cam);
    // Nếu chưa biết codec (cam vừa thêm) -> dò nhanh 1 lần qua go2rtc nội bộ
    if (!subCodec && !forceTranscode) {
        const info = await probeRtspStream(`rtsp://${GO2RTC_HOST}:${GO2RTC_RTSP_PORT}/${cam.id}_sub`);
        if (info && info.ok && info.videoCodec) {
            subCodec = String(info.videoCodec).toLowerCase();
            camCodecCache[cam.id] = { ...(camCodecCache[cam.id] || {}), subCodec, mainCodec: cam.rtspSub ? (camCodecCache[cam.id]?.mainCodec || '') : subCodec };
            const target = nvrConfig.cameras.find(c => c.id === cam.id);
            if (target && target.codecSub !== subCodec) {
                target.codecSub = subCodec;
                if (!target.rtspSub) target.codecMain = subCodec;
                saveConfig();
            }
        }
    }

    // Tự động chuyển H.264 nếu luồng phụ là H.265/HEVC (hoặc codec không phải h264)
    const needTranscode = forceTranscode || (subCodec !== '' && subCodec !== 'h264');
    const desiredMode = needTranscode ? 'transcode_h264' : 'copy_h264';

    const existing = liveHlsWorkers[cam.id];
    if (existing && existing.proc && existing.mode === desiredMode) {
        existing.lastAccess = Date.now();
        return existing;
    }
    if (existing) stopLiveHls(cam.id);

    const dir = path.join(HLS_LIVE_DIR, `${cam.id}_${desiredMode}`);
    try { fs.rmSync(dir, { recursive: true, force: true }); } catch (_) {}
    fs.mkdirSync(dir, { recursive: true, mode: 0o700 });

    const rtspIn = `rtsp://${GO2RTC_HOST}:${GO2RTC_RTSP_PORT}/${cam.id}_sub`;
    const m3u8Path = path.join(dir, 'live.m3u8');
    const segPattern = path.join(dir, 'seg_%05d.ts');

    const useVaapiLive = !!(needTranscode && isVaapiAvailable() && Date.now() > (vaapiLiveFallbackUntil.get(cam.id) || 0));
    const args = ['-hide_banner', '-loglevel', 'error'];
    if (needTranscode) {
        if (useVaapiLive) {
            args.push('-vaapi_device', VAAPI_DEVICE, '-hwaccel', 'vaapi', '-hwaccel_output_format', 'vaapi');
        }
        // QUAN TRỌNG cho H.265: KHÔNG dùng -flags low_delay hay +nobuffer ở đầu vào
        // để bộ giải mã HEVC đợi đúng khung hình gốc (IDR) -> dứt hẳn màn hình xám/nháy chớp lúc mới mở
        args.push(
            '-fflags', '+genpts+discardcorrupt',
            '-flags2', '-showall',
            '-analyzeduration', '1500000',
            '-probesize', '1500000',
            '-rtsp_transport', 'tcp',
            '-i', rtspIn,
            '-map', '0:v:0'
        );
    } else {
        args.push(
            '-fflags', '+genpts+discardcorrupt',
            '-rtsp_transport', 'tcp',
            '-i', rtspIn,
            '-map', '0:v:0'
        );
    }
    if (cam.audioEnabled !== false) {
        args.push('-map', '0:a:0?');
    }
    if (needTranscode && useVaapiLive) {
        // Tăng tốc GPU Intel VAAPI cho Live HLS (driver iHD miễn phí không có VPP; luồng phụ đã nhẹ nên giữ nguyên kích thước)
        args.push(
            '-r', '15',
            '-vf', 'format=nv12|vaapi,hwupload',
            '-c:v', 'h264_vaapi',
            '-rc_mode', 'CQP',
            '-qp', '20',
            '-g', '15',
            '-max_muxing_queue_size', '1024'
        );
    } else if (needTranscode) {
        // Xuất cố định 15fps + baseline + bf=0 + g=15 -> mỗi đoạn đúng tròn 1.0s, PTS/DTS mượt tuyệt đối cho HLS.js & iOS
        args.push(
            '-r', '15',
            '-c:v', 'libx264',
            '-profile:v', 'baseline',
            '-level', '3.1',
            '-preset', 'ultrafast',
            '-tune', 'zerolatency',
            '-pix_fmt', 'yuv420p',
            '-bf', '0',
            '-threads', '1',
            '-vf', 'scale=-2:min(ih\\,576)',
            '-g', '15', '-keyint_min', '15', '-sc_threshold', '0',
            '-b:v', '850k', '-maxrate', '1200k', '-bufsize', '1800k',
            '-max_muxing_queue_size', '1024'
        );
    } else {
        args.push('-c:v', 'copy', '-max_muxing_queue_size', '1024');
    }
    if (cam.audioEnabled !== false) {
        args.push('-c:a', 'aac', '-ar', '16000', '-ac', '1', '-b:a', '48k');
    } else {
        args.push('-an');
    }
    args.push(
        '-f', 'hls',
        '-hls_time', '1',
        '-hls_list_size', '6',
        '-hls_flags', 'delete_segments+omit_endlist+independent_segments+temp_file',
        '-hls_segment_filename', segPattern,
        m3u8Path
    );

    const proc = spawn('ffmpeg', args, { stdio: ['ignore', 'ignore', 'pipe'] });
    const worker = { proc, dir, m3u8Path, mode: desiredMode, usedVaapi: useVaapiLive, lastAccess: Date.now(), startedAt: Date.now(), lastErr: '' };
    liveHlsWorkers[cam.id] = worker;

    proc.stderr.on('data', (chunk) => {
        const msg = chunk.toString('utf8').trim();
        if (msg) worker.lastErr = msg.slice(-200);
    });
    proc.on('exit', (code) => {
        if (!worker.stoppedByUs && worker.usedVaapi && code !== 0 && !fs.existsSync(m3u8Path)) {
            console.warn(`[TBV-NVR][VAAPI Live fallback -> CPU] cam=${cam.id} code=${code} err=${worker.lastErr}`);
            vaapiLiveFallbackUntil.set(cam.id, Date.now() + 10 * 60 * 1000);
        }
        if (liveHlsWorkers[cam.id] === worker) {
            delete liveHlsWorkers[cam.id];
        }
        if (!liveHlsWorkers[cam.id] || liveHlsWorkers[cam.id].dir !== worker.dir) {
            try { fs.rmSync(worker.dir, { recursive: true, force: true }); } catch (_) {}
        }
    });
    return worker;
}

// Tự tắt các luồng Live HLS khi không còn ai mở trình duyệt quá 15 giây -> 0% CPU khi nghỉ
setInterval(() => {
    const now = Date.now();
    for (const [cid, w] of Object.entries(liveHlsWorkers)) {
        if (now - w.lastAccess > 15000) stopLiveHls(cid);
    }
}, 5000);

// =============================================================================
// 4. BỘ GHI HÌNH 24/7 FFMPEG (-c:v copy) & QUÉT ĐOẠN HOÀN CHỈNH
// =============================================================================
const camRuntime = {}; // { [camId]: { proc, stageDir, status, lastSegmentTs, lastErr, offlineAlerted, restartTimer } }

function isLocalMountMode() {
    return nvrConfig.storage.mode === 'local' && !!nvrConfig.storage.localPath;
}
function isSmbMode() {
    const s = nvrConfig.storage;
    return s.mode === 'smb' && !!(s.smb && s.smb.host && s.smb.share);
}
function camNeedsLocal(cam) {
    return !!(isLocalMountMode() && cam.saveLocal);
}
function camNeedsSmb(cam) {
    if (!isSmbMode() || !cam.saveLocal) return false;
    const ids = nvrConfig.storage.smb?.cameraIds;
    if (Array.isArray(ids) && ids.length > 0) {
        return ids.includes(cam.id);
    }
    return true;
}
function camNeedsDrive(cam) {
    const g = nvrConfig.gdrive;
    if (!g.enabled || !g.refreshToken || !cam.saveDrive) return false;
    if (Array.isArray(g.cameraIds) && g.cameraIds.length > 0) {
        return g.cameraIds.includes(cam.id);
    }
    return true;
}

const extDiskHealth = {
    checked: false,
    online: true,
    reason: '',
    lastCheckTs: 0,
    lastChangeTs: 0,
    offlineSinceTs: 0,
    probing: false,
    consecutiveFails: 0
};

function fmtDurationVi(ms) {
    const totalSec = Math.max(1, Math.round(ms / 1000));
    const h = Math.floor(totalSec / 3600);
    const m = Math.floor((totalSec % 3600) / 60);
    const s = totalSec % 60;
    if (h > 0) return `${h} giờ ${m} phút`;
    if (m > 0) return `${m} phút ${s} giây`;
    return `${s} giây`;
}

function isExternalMountAvailable() {
    if (!isLocalMountMode()) return false;
    const p = nvrConfig.storage.localPath;
    if (!p) return false;
    if (extDiskHealth.checked) return !!extDiskHealth.online;
    try {
        if (!fs.existsSync(p)) return false;
        if (/^\/(mnt|media)\//.test(p)) {
            if (fs.statSync(p).dev === fs.statSync('/').dev) return false;
        }
        fs.accessSync(p, fs.constants.W_OK);
        return true;
    } catch (_) {
        return false;
    }
}

function runExtDiskProbeCmd(targetPath, doWriteTest = true) {
    return new Promise((resolve) => {
        const script = [
            'P="$1"',
            '[ -d "$P" ] || { echo "NO_DIR"; exit 11; }',
            'case "$P" in /mnt/*|/media/*)',
            '  D1=$(stat -c %d "$P" 2>/dev/null); D0=$(stat -c %d / 2>/dev/null)',
            '  [ -n "$D1" ] && [ -n "$D0" ] && [ "$D1" != "$D0" ] || { echo "NOT_MOUNTED"; exit 12; }',
            '  ;;',
            'esac',
            'RO=$(awk -v p="$P" \'BEGIN{best="";opts=""} {mp=$2; if (p==mp || index(p, (mp=="/"?"/":mp"/"))==1) { if (length(mp)>length(best)) { best=mp; opts=$4 } }} END{ if (opts ~ /(^|,)ro(,|$)/) print "RO" }\' /proc/mounts 2>/dev/null)',
            '[ "$RO" != "RO" ] || { echo "READ_ONLY"; exit 13; }',
            ...(doWriteTest ? ['dd if=/dev/zero of="$P/.tbv_health_probe" bs=16 count=1 conv=fdatasync 2>/dev/null || { echo "WRITE_FAIL"; exit 14; }'] : ['[ -w "$P" ] || { echo "WRITE_FAIL"; exit 14; }']),
            'echo "OK"'
        ].join('\n');
        execFile('/bin/sh', ['-c', script, '_', targetPath], { timeout: 5000 }, (err, stdout) => {
            const out = String(stdout || '').trim().split('\n').pop() || '';
            if (!err && out === 'OK') return resolve({ ok: true, reason: '' });
            if (err && err.killed) return resolve({ ok: false, reason: 'Ổ cứng ngoài treo / không phản hồi (timeout 5s)' });
            if (out === 'NO_DIR') return resolve({ ok: false, reason: 'Không thấy thư mục ổ cứng ngoài' });
            if (out === 'NOT_MOUNTED') return resolve({ ok: false, reason: 'Ổ cứng ngoài chưa gắn (chưa mount — có thể box Orico đang tắt)' });
            if (out === 'READ_ONLY') return resolve({ ok: false, reason: 'Ổ cứng ngoài bị khóa chỉ đọc (Read-Only do mất kết nối USB)' });
            return resolve({ ok: false, reason: 'Không ghi được dữ liệu xuống ổ cứng ngoài (lỗi I/O hoặc mất nguồn)' });
        });
    });
}

let extDiskQuickRetryTimer = null;
let lastExtDiskWriteProbeTs = 0;
async function probeExternalDiskHealth(forceImmediate = false) {
    if (!isLocalMountMode()) {
        extDiskHealth.checked = false;
        extDiskHealth.online = true;
        extDiskHealth.reason = '';
        extDiskHealth.consecutiveFails = 0;
        extDiskHealth.offlineSinceTs = 0;
        return extDiskHealth;
    }
    const p = nvrConfig.storage.localPath;
    if (!p || extDiskHealth.probing) return extDiskHealth;

    extDiskHealth.probing = true;
    const wasChecked = extDiskHealth.checked;
    const prevOnline = extDiskHealth.online;
    try {
        const needWrite = forceImmediate || !wasChecked || !prevOnline || (Date.now() - lastExtDiskWriteProbeTs >= 300000);
        const res = await runExtDiskProbeCmd(p, needWrite);
        if (needWrite && res.ok) lastExtDiskWriteProbeTs = Date.now();
        extDiskHealth.lastCheckTs = Date.now();

        if (res.ok) {
            extDiskHealth.consecutiveFails = 0;
            if (extDiskQuickRetryTimer) { clearTimeout(extDiskQuickRetryTimer); extDiskQuickRetryTimer = null; }
            extDiskHealth.checked = true;
            extDiskHealth.online = true;
            extDiskHealth.reason = '';

            if (wasChecked && !prevOnline) {
                const downMs = extDiskHealth.offlineSinceTs ? (Date.now() - extDiskHealth.offlineSinceTs) : 0;
                extDiskHealth.lastChangeTs = Date.now();
                extDiskHealth.offlineSinceTs = 0;
                const bmAfter = getEffectiveBufferMode();
                console.log(`[TBV-NVR] 🟢 Ổ cứng ngoài (${p}) ĐÃ BẬT LẠI (ON) -> Tự chuyển nháp: ${bmAfter.toUpperCase()}`);
                addAudit('storage', `Ổ cứng ngoài (${p}) ĐÃ BẬT LẠI (ON) — tự chuyển nháp về ${bmAfter.toUpperCase()}`);
                refreshLocalStatsCache(true).catch(() => {});
                reconcileAllRecorders();
                if (nvrConfig.notify && nvrConfig.notify.telegramEnabled) {
                    const downTxt = downMs > 0 ? `\n⏱️ Thời gian ngắt: ${fmtDurationVi(downMs)}` : '';
                    const bmTxt = bmAfter === 'external' ? 'Ổ cứng ngoài' : (bmAfter === 'ram' ? 'RAM' : 'Ổ chính');
                    sendTelegramAlert(`🟢 [TBV NVR] Ổ CỨNG NGOÀI ĐÃ BẬT LẠI (ON)!\n📁 Đường dẫn: ${p}${downTxt}\n💾 Đã tự động chuyển ghi hình & ghi nháp trở lại: ${bmTxt}.\n🕒 ${getVnNowParts().fullStr}`).catch(() => {});
                }
            }
        } else {
            extDiskHealth.consecutiveFails += 1;
            const shouldFlipOffline = !wasChecked || forceImmediate || extDiskHealth.consecutiveFails >= 2;
            if (!shouldFlipOffline) {
                // Xác minh nhanh lại sau 4 giây để tránh báo giả nếu USB khựng nhẹ 1 nhịp
                if (!extDiskQuickRetryTimer) {
                    extDiskQuickRetryTimer = setTimeout(() => {
                        extDiskQuickRetryTimer = null;
                        probeExternalDiskHealth(false).catch(() => {});
                    }, 4000);
                }
            } else {
                extDiskHealth.checked = true;
                extDiskHealth.online = false;
                extDiskHealth.reason = res.reason;

                if (!wasChecked || prevOnline) {
                    extDiskHealth.lastChangeTs = Date.now();
                    extDiskHealth.offlineSinceTs = Date.now();
                    const bmAfter = getEffectiveBufferMode();
                    console.warn(`[TBV-NVR] 🔴 Ổ cứng ngoài (${p}) ĐÃ NGẮT / OFF: ${res.reason} -> Lùi nháp: ${bmAfter.toUpperCase()}`);
                    addAudit('alert', `Ổ cứng ngoài (${p}) NGẮT / OFF (${res.reason}) — tự lùi nháp sang ${bmAfter.toUpperCase()}`);
                    reconcileAllRecorders();
                    if (nvrConfig.notify && nvrConfig.notify.telegramEnabled) {
                        const bmTxt = bmAfter === 'ram' ? 'RAM (/dev/shm)' : bmAfter.toUpperCase();
                        sendTelegramAlert(`🔴 [TBV NVR] Ổ CỨNG NGOÀI ĐÃ NGẮT (OFF)!\n📁 Đường dẫn: ${p}\n⚠️ Nguyên nhân: ${res.reason}\n🧠 Đã tự động lùi ghi nháp sang ${bmTxt} để bảo vệ ổ hệ thống.\n👉 Hãy kiểm tra nguồn hoặc bấm nút bật trên box Orico!\n🕒 ${getVnNowParts().fullStr}`).catch(() => {});
                    }
                }
            }
        }
    } catch (_) {
    } finally {
        extDiskHealth.probing = false;
    }
    return extDiskHealth;
}

// Giám sát sức khỏe ổ cứng ngoài mỗi 60 giây (test ghi dd mỗi 5 phút) + đồng bộ nơi ghi nháp FFmpeg mỗi 30 giây
setInterval(() => {
    probeExternalDiskHealth(false).catch(() => {});
}, 60000);

setInterval(() => {
    try {
        let needReconcile = false;
        for (const cam of nvrConfig.cameras) {
            const rt = camRuntime[cam.id];
            if (rt && rt.proc) {
                const desiredStage = getStageDirForCam(cam);
                if (rt.stageDir !== desiredStage) {
                    needReconcile = true;
                    break;
                }
            }
        }
        if (needReconcile) reconcileAllRecorders();
    } catch (_) {}
}, 30000);

function getEffectiveBufferMode() {
    const reqMode = nvrConfig.storage.bufferMode || 'os_disk';
    const shmOk = isShmLargeEnough(256);
    if (reqMode === 'external') {
        if (isExternalMountAvailable()) return 'external';
        return shmOk ? 'ram' : 'os_disk';
    }
    if (reqMode === 'ram') {
        return shmOk ? 'ram' : 'os_disk';
    }
    return 'os_disk';
}

function getQueueDir() {
    const bm = getEffectiveBufferMode();
    let d = UPLOAD_QUEUE_DIR;
    if (bm === 'external') d = path.join(nvrConfig.storage.localPath, '.tbv_tmp', 'queue');
    else if (bm === 'ram') d = RAM_QUEUE_DIR;
    try { if (!fs.existsSync(d)) fs.mkdirSync(d, { recursive: true, mode: 0o700 }); } catch (_) {}
    return d;
}

function getPlayCacheDir() {
    const bm = getEffectiveBufferMode();
    let d = PLAY_CACHE_DIR;
    if (bm === 'external') d = path.join(nvrConfig.storage.localPath, '.tbv_tmp', 'play_cache');
    else if (bm === 'ram') d = RAM_PLAY_CACHE_DIR;
    try { if (!fs.existsSync(d)) fs.mkdirSync(d, { recursive: true, mode: 0o700 }); } catch (_) {}
    return d;
}

function getExportDir() {
    const bm = getEffectiveBufferMode();
    let d = EXPORT_DISK_DIR;
    if (bm === 'external') d = path.join(nvrConfig.storage.localPath, '.tbv_tmp', 'exports');
    else if (bm === 'ram') d = RAM_EXPORT_DIR;
    try { if (!fs.existsSync(d)) fs.mkdirSync(d, { recursive: true, mode: 0o700 }); } catch (_) {}
    return d;
}

function getStageDirForCam(cam) {
    const bm = getEffectiveBufferMode();
    let d = path.join(STAGE_DISK_DIR, cam.id);
    if (bm === 'external') {
        d = path.join(nvrConfig.storage.localPath, '.tbv_tmp', 'stage', cam.id);
    } else if (bm === 'ram') {
        const shm = getDiskStatSync('/dev/shm');
        if (shm.ok && shm.freeBytes > 128 * 1024 * 1024) {
            d = path.join(RAM_STAGE_BASE, cam.id);
        }
    }
    try { if (!fs.existsSync(d)) fs.mkdirSync(d, { recursive: true, mode: 0o700 }); } catch (_) {}
    return d;
}

// Quản lý đếm tham chiếu cho file tạm khi cùng đẩy song song lên cả SMB NAS và Google Drive
const tempQueueRefs = new Map(); // filePath -> count
function retainTempQueueFile(filePath, count = 1) {
    if (!filePath || count <= 0) return;
    tempQueueRefs.set(filePath, (tempQueueRefs.get(filePath) || 0) + count);
}
function releaseTempQueueFile(filePath) {
    if (!filePath) return;
    const prev = tempQueueRefs.get(filePath);
    if (prev !== undefined) {
        if (prev > 1) {
            tempQueueRefs.set(filePath, prev - 1);
            return;
        }
        tempQueueRefs.delete(filePath);
    }
    try { if (fs.existsSync(filePath)) fs.unlinkSync(filePath); } catch (_) {}
}

function prunePlayCache(dirPath, maxBytes) {
    try {
        if (!dirPath || !fs.existsSync(dirPath)) return;
        const cacheFiles = fs.readdirSync(dirPath).map(f => {
            const p = path.join(dirPath, f);
            try {
                const st = fs.statSync(p);
                return st.isFile() ? { p, size: st.size, atime: st.atimeMs || st.mtimeMs } : null;
            } catch (_) { return null; }
        }).filter(Boolean).sort((a, b) => a.atime - b.atime);
        let cSum = cacheFiles.reduce((a, b) => a + b.size, 0);
        for (const cf of cacheFiles) {
            if (cSum <= maxBytes) break;
            try { fs.unlinkSync(cf.p); cSum -= cf.size; } catch (_) {}
        }
    } catch (_) {}
}

function stopCameraRecorder(camId) {
    const rt = camRuntime[camId];
    if (!rt) return;
    if (rt.restartTimer) { clearTimeout(rt.restartTimer); rt.restartTimer = null; }
    if (rt.proc) {
        try { rt.proc.kill('SIGTERM'); } catch (e) {}
        const p = rt.proc;
        setTimeout(() => { try { p.kill('SIGKILL'); } catch (e) {} }, 2500);
        rt.proc = null;
    }
    rt.status = 'stopped';
}

function startCameraRecorder(cam) {
    if (!cam || cam.enabled === false) {
        stopCameraRecorder(cam?.id);
        return;
    }
    const needLocal = camNeedsLocal(cam);
    const needSmb = camNeedsSmb(cam);
    const needDrive = camNeedsDrive(cam);
    if (cam.recordMode === 'off' || (!needLocal && !needSmb && !needDrive)) {
        stopCameraRecorder(cam.id);
        camRuntime[cam.id] = {
            ...(camRuntime[cam.id] || {}),
            proc: null,
            status: 'live_only',
            lastErr: ''
        };
        return;
    }

    const rt = camRuntime[cam.id] || {
        proc: null, stageDir: '', status: 'starting',
        lastSegmentTs: Date.now(), lastErr: '', offlineAlerted: false, restartTimer: null
    };
    camRuntime[cam.id] = rt;

    if (rt.proc) {
        rt.status = 'recording';
        return; // Đang chạy rồi
    }

    const stageDir = getStageDirForCam(cam);
    rt.stageDir = stageDir;
    rt.status = 'recording';
    rt.startedAt = Date.now();

    const segSec = Math.max(30, Math.min(600, parseInt(nvrConfig.storage.segmentSeconds || 60, 10)));
    const rtspInput = `rtsp://${GO2RTC_HOST}:${GO2RTC_RTSP_PORT}/${cam.id}_main`;
    const outPattern = path.join(stageDir, '%Y-%m-%d_%H-%M-%S.mp4');

    const args = [
        '-hide_banner', '-loglevel', 'error',
        '-rtsp_transport', 'tcp',
        '-i', rtspInput,
        '-map', '0:v:0'
    ];
    if (cam.audioEnabled !== false) {
        args.push('-map', '0:a:0?', '-c:v', 'copy', '-c:a', 'aac', '-ar', '16000', '-ac', '1', '-b:a', '48k');
    } else {
        args.push('-an', '-c:v', 'copy');
    }
    args.push(
        '-f', 'segment',
        '-segment_time', String(segSec),
        '-segment_atclocktime', '1',
        '-reset_timestamps', '1',
        '-strftime', '1',
        '-segment_format', 'mp4',
        '-segment_format_options', 'movflags=+faststart',
        outPattern
    );

    const proc = spawn('ffmpeg', args, { stdio: ['ignore', 'ignore', 'pipe'] });
    rt.proc = proc;

    proc.stderr.on('data', (chunk) => {
        const msg = chunk.toString('utf8').trim();
        if (msg) rt.lastErr = msg.slice(-240);
    });

    proc.on('exit', (code) => {
        // Bỏ qua sự kiện thoát của tiến trình FFmpeg cũ khi đã khởi tạo tiến trình mới (VD: đổi nơi ghi nháp)
        if (rt.proc !== proc) return;
        rt.proc = null;
        if (rt.status === 'stopped') return;
        rt.status = 'reconnecting';
        rt.restartTimer = setTimeout(() => {
            rt.restartTimer = null;
            const freshCam = nvrConfig.cameras.find(c => c.id === cam.id);
            if (freshCam) startCameraRecorder(freshCam);
        }, 6000);
    });
}

function reconcileAllRecorders() {
    const validIds = new Set(nvrConfig.cameras.map(c => c.id));
    for (const id of Object.keys(camRuntime)) {
        if (!validIds.has(id)) {
            stopCameraRecorder(id);
            delete camRuntime[id];
        }
    }
    for (const cam of nvrConfig.cameras) {
        const needRec = cam.enabled !== false && cam.recordMode !== 'off' && (camNeedsLocal(cam) || camNeedsSmb(cam) || camNeedsDrive(cam));
        const rt = camRuntime[cam.id];
        if (!needRec) {
            stopCameraRecorder(cam.id);
            camRuntime[cam.id] = { ...(rt || {}), proc: null, status: cam.enabled === false ? 'disabled' : 'live_only' };
        } else {
            const desiredStage = getStageDirForCam(cam);
            if (rt && rt.proc && rt.stageDir !== desiredStage) {
                stopCameraRecorder(cam.id);
            }
            startCameraRecorder(cam);
        }
    }
}

async function moveFileSafe(src, dst) {
    const dir = path.dirname(dst);
    await fs.promises.mkdir(dir, { recursive: true });
    try {
        await fs.promises.rename(src, dst);
    } catch (e) {
        if (e.code === 'EXDEV') {
            await fs.promises.copyFile(src, dst);
            await fs.promises.unlink(src);
        } else {
            throw e;
        }
    }
}

// Quét các đoạn .mp4 đã ghi xong mỗi 5 giây -> chuyển vào Ổ cứng và/hoặc đẩy hàng đợi Google Drive
let _processingSegments = false;
async function processFinishedSegments() {
    if (_processingSegments) return;
    _processingSegments = true;
    try {
    const now = Date.now();
    const segSec = Math.max(30, Math.min(600, parseInt(nvrConfig.storage.segmentSeconds || 60, 10)));

    for (const cam of nvrConfig.cameras) {
        const dirsToScan = new Set([path.join(STAGE_DISK_DIR, cam.id)]);
        if (fs.existsSync(path.join(RAM_STAGE_BASE, cam.id))) {
            dirsToScan.add(path.join(RAM_STAGE_BASE, cam.id));
        }
        if (nvrConfig.storage.localPath) {
            const extStage = path.join(nvrConfig.storage.localPath, '.tbv_tmp', 'stage', cam.id);
            if (fs.existsSync(extStage)) dirsToScan.add(extStage);
        }

        const needLocal = camNeedsLocal(cam);
        const needSmb = camNeedsSmb(cam);
        const needDrive = camNeedsDrive(cam);
        const camSlug = sanitizeFolderName(cam.name, cam.id);

        for (const sDir of dirsToScan) {
            if (!fs.existsSync(sDir)) continue;
            let files = [];
            try {
                files = fs.readdirSync(sDir).filter(f => f.endsWith('.mp4')).sort();
            } catch (e) { continue; }
            if (!files.length) continue;

            for (let i = 0; i < files.length; i++) {
                const fn = files[i];
                const full = path.join(sDir, fn);
                let st;
                try { st = fs.statSync(full); } catch (e) { continue; }

                const isLast = (i === files.length - 1);
                // File đang ghi là file mới nhất chưa quá (segSec + 15s)
                if (isLast && (now - st.mtimeMs) < (segSec + 15) * 1000) continue;
                // Chờ thêm 2s sau lần ghi cuối để ffmpeg hoàn tất moov atom (+faststart)
                if ((now - st.mtimeMs) < 2500) continue;

                // File lỗi quá nhỏ -> xóa
                if (st.size < 16384) {
                    try { fs.unlinkSync(full); } catch (_) {}
                    continue;
                }

                const rt = camRuntime[cam.id];
                if (rt) {
                    rt.lastSegmentTs = now;
                    rt.offlineAlerted = false;
                }

                // Giữ nguyên chuẩn đặt tên YYYY-MM-DD_HH-MM-SS.mp4 giống LiteNVR
                const m = fn.match(/^(\d{4}-\d{2}-\d{2})_(\d{2}-\d{2}-\d{2})\.mp4$/);
                const dateStr = m ? m[1] : getVnNowParts(st.mtimeMs).dateIso;
                const clipName = m ? fn : `${dateStr}_${fn}`;

                let localDest = null;
                if (needLocal && nvrConfig.storage.localPath && isExternalMountAvailable()) {
                    try {
                        localDest = path.join(nvrConfig.storage.localPath, dateStr, camSlug, clipName);
                        await moveFileSafe(full, localDest);
                        localStats.savedCount = (localStats.savedCount || 0) + 1;
                        localStats.savedBytes = (localStats.savedBytes || 0) + Number(st.size || 0);
                        localStats.lastErr = '';
                        pushLocalRecentLog({
                            camName: cam.name,
                            fileName: clipName,
                            size: st.size,
                            status: 'done'
                        });
                    } catch (e) {
                        localDest = null;
                        localStats.errorCount = (localStats.errorCount || 0) + 1;
                        localStats.lastErr = (e && e.message) ? e.message : 'Lỗi ghi file vào ổ cứng';
                        pushLocalRecentLog({
                            camName: cam.name,
                            fileName: clipName,
                            size: st.size,
                            status: 'error',
                            error: localStats.lastErr.slice(0, 100)
                        });
                    }
                }

                const remoteCount = (needSmb ? 1 : 0) + (needDrive ? 1 : 0);
                if (remoteCount > 0) {
                    let uploadSrc = localDest;
                    let deleteAfter = false;
                    if (!uploadSrc) {
                        // Đưa vào hàng đợi đệm theo chế độ đã chọn (RAM / Ổ ngoài / Ổ Ubuntu) và dùng chung cho cả SMB + Drive
                        const qDest = path.join(getQueueDir(), `${cam.id}__${dateStr}__${clipName}`);
                        try {
                            await moveFileSafe(full, qDest);
                            uploadSrc = qDest;
                            deleteAfter = true;
                            retainTempQueueFile(uploadSrc, remoteCount);
                        } catch (e) { uploadSrc = null; }
                    }
                    if (uploadSrc) {
                        if (needSmb) {
                            enqueueSmbUpload({
                                filePath: uploadSrc,
                                camId: cam.id,
                                camName: cam.name,
                                camSlug,
                                dateStr,
                                fileName: clipName,
                                size: st.size,
                                deleteAfterUpload: deleteAfter
                            });
                        }
                        if (needDrive) {
                            enqueueDriveUpload({
                                filePath: uploadSrc,
                                camId: cam.id,
                                camName: cam.name,
                                camSlug,
                                dateStr,
                                fileName: clipName,
                                size: st.size,
                                deleteAfterUpload: deleteAfter
                            });
                        }
                    }
                } else if (!localDest) {
                    // Tất cả đích lưu đã tắt -> dọn file tạm
                    try { fs.unlinkSync(full); } catch (_) {}
                }
            }
        }

        // Giám sát watchdog camera bị treo/mất kết nối
        const rt = camRuntime[cam.id];
        if (rt && rt.proc && nvrConfig.notify.telegramEnabled && nvrConfig.notify.alertOffline) {
            const limitMs = Math.max(60, (nvrConfig.notify.offlineDelaySec || 60) + segSec) * 1000;
            if (now - (rt.lastSegmentTs || rt.startedAt || now) > limitMs && !rt.offlineAlerted) {
                rt.offlineAlerted = true;
                sendTelegramAlert(`🚨 [TBV NVR] Camera "${cam.name}" mất tín hiệu ghi hình quá ${Math.round(limitMs / 1000)} giây!\nLỗi: ${rt.lastErr || 'Không nhận được luồng RTSP'}`).catch(() => {});
                addAudit('alert', `Camera "${cam.name}" mất tín hiệu ghi hình`);
            }
        }
    }
    } finally {
        _processingSegments = false;
    }
}
setInterval(() => { processFinishedSegments().catch(() => {}); }, 5000);

// =============================================================================
// 5. GOOGLE DRIVE OAUTH DEVICE FLOW + TẢI LÊN + TỰ ĐỘNG DỌN VĨNH VIỄN
// =============================================================================
let gdriveTokenCache = { accessToken: '', expiresAt: 0 };
let gdriveFolderCache = new Map(); // key -> folderId
let gdriveFolderLocks = new Map(); // key -> Promise<folderId> (khóa chống tạo trùng thư mục khi tải song song)
let gdriveQuotaCache = { ts: 0, data: null };
let gdrivePendingDeviceFlow = null;

const gdriveKeepAliveAgent = new https.Agent({ keepAlive: true, maxSockets: 16 });

function httpsJsonRequest(urlStr, method = 'GET', headers = {}, bodyStr = null, timeoutMs = 15000) {
    return new Promise((resolve, reject) => {
        const u = new URL(urlStr);
        const bodyBuf = bodyStr ? Buffer.from(bodyStr, 'utf8') : null;
        const hdrs = { ...headers };
        if (bodyBuf && !hdrs['Content-Length']) hdrs['Content-Length'] = bodyBuf.length;
        const req = https.request({
            hostname: u.hostname,
            port: u.port || 443,
            path: u.pathname + u.search,
            method,
            headers: hdrs,
            agent: gdriveKeepAliveAgent,
            timeout: timeoutMs
        }, (res) => {
            let raw = '';
            res.on('data', c => { raw += c; });
            res.on('end', () => {
                let json = null;
                try { json = raw ? JSON.parse(raw) : {}; } catch (_) {}
                resolve({ status: res.statusCode, headers: res.headers, raw, json });
            });
        });
        req.on('timeout', () => { req.destroy(); reject(new Error('Google API timeout')); });
        req.on('error', reject);
        if (bodyBuf) req.write(bodyBuf);
        req.end();
    });
}

async function getDriveAccessToken(forceRefresh = false) {
    const g = nvrConfig.gdrive;
    if (!g.clientId || !g.clientSecret || !g.refreshToken) {
        throw new Error('Chưa kết nối Google Drive');
    }
    if (!forceRefresh && gdriveTokenCache.accessToken && Date.now() < gdriveTokenCache.expiresAt - 120000) {
        return gdriveTokenCache.accessToken;
    }
    const form = new URLSearchParams({
        client_id: g.clientId.trim(),
        client_secret: g.clientSecret.trim(),
        refresh_token: g.refreshToken.trim(),
        grant_type: 'refresh_token'
    }).toString();

    const r = await httpsJsonRequest('https://oauth2.googleapis.com/token', 'POST', {
        'Content-Type': 'application/x-www-form-urlencoded'
    }, form);

    if (!r.json || !r.json.access_token) {
        throw new Error((r.json && (r.json.error_description || r.json.error)) || `HTTP ${r.status}`);
    }
    gdriveTokenCache = {
        accessToken: r.json.access_token,
        expiresAt: Date.now() + (r.json.expires_in || 3600) * 1000
    };
    return gdriveTokenCache.accessToken;
}

async function fetchDriveAbout(force = false) {
    if (!force && gdriveQuotaCache.data && Date.now() - gdriveQuotaCache.ts < 60000) {
        return gdriveQuotaCache.data;
    }
    const token = await getDriveAccessToken(force);
    const r = await httpsJsonRequest(
        'https://www.googleapis.com/drive/v3/about?fields=user(emailAddress,displayName),storageQuota(limit,usage,usageInDrive)',
        'GET',
        { Authorization: `Bearer ${token}` }
    );
    if (r.status !== 200 || !r.json) {
        throw new Error((r.json && r.json.error && r.json.error.message) || `Lỗi Google Drive HTTP ${r.status}`);
    }
    const q = r.json.storageQuota || {};
    const limit = Number(q.limit || 0);
    const usage = Number(q.usage || 0);
    const free = Math.max(0, limit - usage);
    const out = {
        email: r.json.user?.emailAddress || '',
        displayName: r.json.user?.displayName || '',
        limitBytes: limit,
        usedBytes: usage,
        freeBytes: free
    };
    gdriveQuotaCache = { ts: Date.now(), data: out };
    return out;
}

async function ensureDriveFolder(name, parentId = null) {
    const cleanName = String(name || '').normalize('NFC').trim();
    const cacheKey = `${parentId || 'root'}::${cleanName}`;
    if (gdriveFolderCache.has(cacheKey)) return gdriveFolderCache.get(cacheKey);
    if (gdriveFolderLocks.has(cacheKey)) return gdriveFolderLocks.get(cacheKey);

    const p = (async () => {
        const token = await getDriveAccessToken();
        const esc = cleanName.replace(/\\/g, '\\\\').replace(/'/g, "\\'");
        let q = `name='${esc}' and mimeType='application/vnd.google-apps.folder' and trashed=false`;
        if (parentId) q += ` and '${parentId}' in parents`;

        const searchUrl = `https://www.googleapis.com/drive/v3/files?q=${encodeURIComponent(q)}&orderBy=createdTime%20asc&fields=files(id,name)&pageSize=5`;
        const sr = await httpsJsonRequest(searchUrl, 'GET', { Authorization: `Bearer ${token}` });
        if (sr.status === 200 && sr.json && Array.isArray(sr.json.files) && sr.json.files.length > 0) {
            const fid = sr.json.files[0].id;
            gdriveFolderCache.set(cacheKey, fid);
            return fid;
        }

        const meta = { name: cleanName, mimeType: 'application/vnd.google-apps.folder' };
        if (parentId) meta.parents = [parentId];
        const cr = await httpsJsonRequest(
            'https://www.googleapis.com/drive/v3/files?fields=id,name',
            'POST',
            { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
            JSON.stringify(meta)
        );
        if (cr.status >= 200 && cr.status < 300 && cr.json && cr.json.id) {
            gdriveFolderCache.set(cacheKey, cr.json.id);
            return cr.json.id;
        }
        throw new Error(`Không tạo được thư mục Drive "${cleanName}" (HTTP ${cr.status})`);
    })().finally(() => {
        gdriveFolderLocks.delete(cacheKey);
    });

    gdriveFolderLocks.set(cacheKey, p);
    return p;
}

async function listDriveItems(q, fields = 'nextPageToken,files(id,name,size,mimeType,createdTime)') {
    const out = [];
    let pageToken = '';
    for (let page = 0; page < 50; page++) {
        const token = await getDriveAccessToken();
        let url = `https://www.googleapis.com/drive/v3/files?q=${encodeURIComponent(q)}&fields=${encodeURIComponent(fields)}&pageSize=1000`;
        if (pageToken) url += `&pageToken=${encodeURIComponent(pageToken)}`;
        const r = await httpsJsonRequest(url, 'GET', { Authorization: `Bearer ${token}` }, null, 25000);
        if (r.status !== 200 || !r.json) {
            throw new Error(`Drive list HTTP ${r.status}`);
        }
        if (Array.isArray(r.json.files)) out.push(...r.json.files);
        if (!r.json.nextPageToken) break;
        pageToken = r.json.nextPageToken;
    }
    return out;
}

async function findDriveFoldersByName(name, parentId = null) {
    const cleanName = String(name || '').normalize('NFC').trim();
    const esc = cleanName.replace(/\\/g, '\\\\').replace(/'/g, "\\'");
    let q = `name='${esc}' and mimeType='application/vnd.google-apps.folder' and trashed=false`;
    if (parentId) q += ` and '${parentId}' in parents`;
    return listDriveItems(q, 'nextPageToken,files(id,name)');
}

function getSearchRootNames(includeLiteNvr = true) {
    const rootName = (nvrConfig.gdrive.rootFolderName || 'TBV_NVR').trim() || 'TBV_NVR';
    const names = [rootName];
    if (includeLiteNvr && rootName.toLowerCase() !== 'litenvr') names.push('LiteNVR');
    return names;
}

function matchCameraByFolderName(folderName) {
    const key = normalizeCamKey(folderName);
    if (!key) return null;
    for (const c of nvrConfig.cameras) {
        if (normalizeCamKey(c.name) === key || normalizeCamKey(c.id) === key) return c;
    }
    return null;
}

const dayDriveSyncCache = new Map(); // `${cam.id}|${dateStr}` -> ts
async function syncDriveDayForCamera(cam, dateStr, force = false) {
    if (!nvrConfig.gdrive.refreshToken) return 0;
    const cacheKey = `${cam.id}|${dateStr}`;
    if (!force && Date.now() - (dayDriveSyncCache.get(cacheKey) || 0) < 60000) return 0;
    dayDriveSyncCache.set(cacheKey, Date.now());

    const camKey = normalizeCamKey(cam.name);
    const existingIds = new Set(driveIndex.files.map(f => f.fileId));
    let added = 0;

    try {
        const rootNames = getSearchRootNames(true);
        for (const rName of rootNames) {
            const roots = await findDriveFoldersByName(rName, null);
            for (const rf of roots) {
                const dateFolders = await findDriveFoldersByName(dateStr, rf.id);
                for (const df of dateFolders) {
                    const camFolders = await listDriveItems(
                        `'${df.id}' in parents and mimeType='application/vnd.google-apps.folder' and trashed=false`,
                        'nextPageToken,files(id,name)'
                    );
                    for (const cf of camFolders) {
                        if (normalizeCamKey(cf.name) !== camKey) continue;
                        const clips = await listDriveItems(
                            `'${cf.id}' in parents and mimeType!='application/vnd.google-apps.folder' and trashed=false`,
                            'nextPageToken,files(id,name,size,createdTime)'
                        );
                        for (const clip of clips) {
                            if (!String(clip.name || '').endsWith('.mp4')) continue;
                            if (existingIds.has(clip.id)) continue;
                            existingIds.add(clip.id);
                            const sz = Number(clip.size || 0);
                            driveIndex.files.push({
                                fileId: clip.id,
                                camId: cam.id,
                                camName: cam.name,
                                camSlug: cf.name,
                                dateStr,
                                fileName: clip.name,
                                size: sz,
                                uploadedAt: clip.createdTime ? Date.parse(clip.createdTime) : Date.now()
                            });
                            added++;
                        }
                    }
                }
            }
        }
        if (added > 0) {
            driveIndex.stats.uploadedCount = driveIndex.files.length;
            driveIndex.stats.uploadedBytes = driveIndex.files.reduce((a, b) => a + (Number(b.size) || 0), 0);
            markDriveIndexDirty();
        }
    } catch (e) {
        console.error('[TBV-NVR] syncDriveDayForCamera err:', e.message);
    }
    return added;
}

let driveSyncState = {
    running: false,
    progressText: '',
    scannedDates: 0,
    totalDates: 0,
    foundFiles: 0,
    addedFiles: 0,
    doneAt: 0,
    error: ''
};

async function runFullDriveIndexSync(includeLiteNvr = true) {
    if (driveSyncState.running) return;
    driveSyncState = {
        running: true,
        progressText: 'Đang liệt kê thư mục ngày trên Google Drive...',
        scannedDates: 0,
        totalDates: 0,
        foundFiles: 0,
        addedFiles: 0,
        doneAt: 0,
        error: ''
    };
    try {
        const rootNames = getSearchRootNames(includeLiteNvr);
        const existingById = new Map(driveIndex.files.map(f => [f.fileId, f]));
        const dateTasks = [];

        for (const rName of rootNames) {
            const roots = await findDriveFoldersByName(rName, null);
            for (const rf of roots) {
                const subDates = await listDriveItems(
                    `'${rf.id}' in parents and mimeType='application/vnd.google-apps.folder' and trashed=false`,
                    'nextPageToken,files(id,name)'
                );
                for (const d of subDates) {
                    if (/^\d{4}-\d{2}-\d{2}$/.test(String(d.name || '').trim())) {
                        dateTasks.push({ rootName: rName, dateStr: d.name.trim(), folderId: d.id });
                    }
                }
            }
        }

        // Quét từ ngày mới nhất lùi về cũ nhất để xem lại ngày gần nhất có ngay lập tức
        dateTasks.sort((a, b) => b.dateStr.localeCompare(a.dateStr));
        driveSyncState.totalDates = dateTasks.length;

        for (const dt of dateTasks) {
            driveSyncState.progressText = `Đang quét ${dt.rootName}/${dt.dateStr} (${driveSyncState.scannedDates + 1}/${dateTasks.length}) · ${driveSyncState.foundFiles} đoạn...`;
            const camFolders = await listDriveItems(
                `'${dt.folderId}' in parents and mimeType='application/vnd.google-apps.folder' and trashed=false`,
                'nextPageToken,files(id,name)'
            );
            for (const cf of camFolders) {
                const matchedCam = matchCameraByFolderName(cf.name);
                const clips = await listDriveItems(
                    `'${cf.id}' in parents and mimeType!='application/vnd.google-apps.folder' and trashed=false`,
                    'nextPageToken,files(id,name,size,createdTime)'
                );
                for (const clip of clips) {
                    if (!String(clip.name || '').endsWith('.mp4')) continue;
                    driveSyncState.foundFiles++;
                    const prev = existingById.get(clip.id);
                    if (prev) {
                        if (matchedCam && prev.camId !== matchedCam.id) {
                            prev.camId = matchedCam.id;
                            prev.camName = matchedCam.name;
                        }
                        continue;
                    }
                    const rec = {
                        fileId: clip.id,
                        camId: matchedCam ? matchedCam.id : ('ext_' + normalizeCamKey(cf.name)),
                        camName: matchedCam ? matchedCam.name : cf.name,
                        camSlug: cf.name,
                        dateStr: dt.dateStr,
                        fileName: clip.name,
                        size: Number(clip.size || 0),
                        uploadedAt: clip.createdTime ? Date.parse(clip.createdTime) : Date.now()
                    };
                    driveIndex.files.push(rec);
                    existingById.set(clip.id, rec);
                    driveSyncState.addedFiles++;
                }
            }
            driveSyncState.scannedDates++;
            if (driveSyncState.addedFiles > 0 && driveSyncState.scannedDates % 3 === 0) {
                driveIndex.stats.uploadedCount = driveIndex.files.length;
                driveIndex.stats.uploadedBytes = driveIndex.files.reduce((a, b) => a + (Number(b.size) || 0), 0);
                markDriveIndexDirty();
            }
        }

        driveIndex.stats.uploadedCount = driveIndex.files.length;
        driveIndex.stats.uploadedBytes = driveIndex.files.reduce((a, b) => a + (Number(b.size) || 0), 0);
        markDriveIndexDirty();
        await flushDriveIndexAsync();
        driveSyncState.progressText = `✅ Hoàn tất đồng bộ ${dateTasks.length} thư mục ngày · Tổng ${driveIndex.files.length} đoạn (thêm mới ${driveSyncState.addedFiles} đoạn)!`;
        driveSyncState.doneAt = Date.now();
        addAudit('gdrive', `Đồng bộ chỉ mục Drive xong: tổng ${driveIndex.files.length} đoạn (+${driveSyncState.addedFiles})`);
    } catch (e) {
        driveSyncState.error = e.message || 'Lỗi đồng bộ Google Drive';
        driveSyncState.progressText = '❌ ' + driveSyncState.error;
    } finally {
        driveSyncState.running = false;
    }
}

async function uploadFileToDrive(item) {
    if (!fs.existsSync(item.filePath)) return null;
    const stat = fs.statSync(item.filePath);
    if (stat.size < 1024) return null;

    const token = await getDriveAccessToken();
    const rootName = (nvrConfig.gdrive.rootFolderName || 'TBV_NVR').trim() || 'TBV_NVR';
    const rootId = await ensureDriveFolder(rootName, null);
    if (nvrConfig.gdrive.rootFolderId !== rootId) {
        nvrConfig.gdrive.rootFolderId = rootId;
        saveConfig();
    }
    const dateId = await ensureDriveFolder(item.dateStr, rootId);
    const camFolderName = sanitizeFolderName(item.camName, item.camId);
    const camIdFolder = await ensureDriveFolder(camFolderName, dateId);

    // Khởi tạo phiên Resumable Upload
    const initRes = await httpsJsonRequest(
        'https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable&fields=id,name,size',
        'POST',
        {
            Authorization: `Bearer ${token}`,
            'Content-Type': 'application/json; charset=UTF-8',
            'X-Upload-Content-Type': 'video/mp4',
            'X-Upload-Content-Length': String(stat.size)
        },
        JSON.stringify({ name: item.fileName, parents: [camIdFolder] }),
        20000
    );
    const uploadUrl = initRes.headers && initRes.headers.location;
    if (!uploadUrl) {
        if (initRes.status === 404) gdriveFolderCache.clear();
        throw new Error(`Không lấy được URL upload Drive (HTTP ${initRes.status})`);
    }

    // Stream file từ đĩa/RAM lên Google Drive (không nạp cả file vào RAM)
    const result = await new Promise((resolve, reject) => {
        const u = new URL(uploadUrl);
        const req = https.request({
            hostname: u.hostname,
            port: u.port || 443,
            path: u.pathname + u.search,
            method: 'PUT',
            headers: {
                'Content-Type': 'video/mp4',
                'Content-Length': String(stat.size)
            },
            timeout: 180000
        }, (res) => {
            let raw = '';
            res.on('data', c => { raw += c; });
            res.on('end', () => {
                if (res.statusCode >= 200 && res.statusCode < 300) {
                    try { resolve(JSON.parse(raw || '{}')); } catch (_) { resolve({}); }
                } else {
                    reject(new Error(`Drive PUT HTTP ${res.statusCode}: ${raw.slice(0, 150)}`));
                }
            });
        });
        req.on('timeout', () => { req.destroy(); reject(new Error('Drive upload timeout')); });
        req.on('error', reject);
        const rs = fs.createReadStream(item.filePath);
        rs.on('error', (err) => { req.destroy(); reject(err); });
        rs.pipe(req);
    });

    if (result && result.id) {
        driveIndex.files.push({
            fileId: result.id,
            camId: item.camId,
            camName: item.camName,
            camSlug: camFolderName,
            dateStr: item.dateStr,
            fileName: item.fileName,
            size: stat.size,
            uploadedAt: Date.now()
        });
        driveIndex.stats.uploadedCount = (driveIndex.stats.uploadedCount || 0) + 1;
        driveIndex.stats.uploadedBytes = (driveIndex.stats.uploadedBytes || 0) + stat.size;
        markDriveIndexDirty();
    }
    return result;
}

const driveQueue = [];
const driveActiveMap = new Map(); // filePath -> active item info
const driveFailedItems = []; // giữ tối đa 40 file lỗi để bấm "Thử lại file lỗi"
const driveRecentLog = []; // 60 dòng nhật ký tải gần nhất hiển thị giống LiteNVR
let driveActiveUploads = 0;
let lastDriveErr = '';

// Nạp sẵn 25 bản ghi mới nhất từ driveIndex khi khởi động lại dịch vụ để bảng log không bị trống
(function seedDriveRecentLog() {
    try {
        if (!Array.isArray(driveIndex.files) || !driveIndex.files.length) return;
        const newest = [...driveIndex.files]
            .sort((a, b) => (b.uploadedAt || 0) - (a.uploadedAt || 0))
            .slice(0, 25);
        for (const f of newest) {
            driveRecentLog.push({
                ts: f.uploadedAt || Date.now(),
                time: getVnNowParts(f.uploadedAt || Date.now()).fullStr,
                camName: f.camName || f.camSlug || 'Camera',
                fileName: f.fileName || '',
                size: Number(f.size || 0),
                status: 'done',
                error: ''
            });
        }
    } catch (_) {}
})();

function pushDriveRecentLog(entry) {
    // Gộp nếu cùng fileName & camName đã có dòng gần đây (VD: thử lại thành công -> cập nhật)
    const idx = driveRecentLog.findIndex(x => x.camName === entry.camName && x.fileName === entry.fileName);
    if (idx !== -1) driveRecentLog.splice(idx, 1);
    driveRecentLog.unshift({
        ts: Date.now(),
        time: getVnNowParts().fullStr,
        camName: entry.camName || 'Camera',
        fileName: entry.fileName || '',
        size: Number(entry.size || 0),
        status: entry.status || 'done',
        error: entry.error || ''
    });
    if (driveRecentLog.length > 60) driveRecentLog.length = 60;
}

function getDriveRecentView() {
    const activeRows = Array.from(driveActiveMap.values()).map(it => ({
        ts: it.startedAt || Date.now(),
        time: getVnNowParts(it.startedAt || Date.now()).fullStr,
        camName: it.camName || 'Camera',
        fileName: it.fileName || '',
        size: Number(it.size || 0),
        status: 'uploading',
        error: ''
    }));
    const activeKeys = new Set(activeRows.map(r => `${r.camName}|${r.fileName}`));
    const rest = driveRecentLog.filter(r => !activeKeys.has(`${r.camName}|${r.fileName}`));
    return [...activeRows, ...rest].slice(0, 50);
}

function enqueueDriveUpload(item) {
    if (driveQueue.some(x => x.filePath === item.filePath) || driveActiveMap.has(item.filePath)) return;
    // Van an toàn: bảo vệ RAM (/dev/shm) khi mất mạng lâu -> tự xả file cũ nhất nếu vượt ngưỡng
    const maxQueueLen = (getEffectiveBufferMode() === 'ram') ? 75 : 250;
    if (driveQueue.length > maxQueueLen) {
        const dropped = driveQueue.shift();
        if (dropped && dropped.deleteAfterUpload) releaseTempQueueFile(dropped.filePath);
    }
    driveQueue.push(item);
    pumpDriveQueue();
}

function pumpDriveQueue() {
    const g = nvrConfig.gdrive;
    if (!g.enabled || !g.refreshToken) return;
    const maxConc = Math.max(1, Math.min(8, parseInt(g.concurrency || 4, 10)));
    while (driveActiveUploads < maxConc && driveQueue.length > 0) {
        const item = driveQueue.shift();
        item.startedAt = Date.now();
        driveActiveUploads++;
        driveActiveMap.set(item.filePath, item);
        uploadFileToDrive(item)
            .then((res) => {
                lastDriveErr = '';
                if (res && res.id) {
                    pushDriveRecentLog({
                        camName: item.camName,
                        fileName: item.fileName,
                        size: item.size,
                        status: 'done'
                    });
                }
                if (item.deleteAfterUpload) releaseTempQueueFile(item.filePath);
            })
            .catch((err) => {
                const errMsg = (err && err.message) ? err.message : 'Lỗi tải lên Drive';
                lastDriveErr = errMsg;
                driveIndex.stats.errorCount = (driveIndex.stats.errorCount || 0) + 1;
                markDriveIndexDirty();
                item.retries = (item.retries || 0) + 1;
                if (item.retries <= 3 && fs.existsSync(item.filePath)) {
                    setTimeout(() => { driveQueue.push(item); pumpDriveQueue(); }, 15000 * item.retries);
                } else {
                    pushDriveRecentLog({
                        camName: item.camName,
                        fileName: item.fileName,
                        size: item.size,
                        status: 'error',
                        error: errMsg.slice(0, 100)
                    });
                    // Giữ lại tối đa 40 file lỗi để người dùng có thể bấm "Thử lại file lỗi"
                    if (fs.existsSync(item.filePath)) {
                        if (!driveFailedItems.some(f => f.filePath === item.filePath)) {
                            driveFailedItems.push({ ...item, lastError: errMsg });
                        }
                        while (driveFailedItems.length > 40) {
                            const oldFail = driveFailedItems.shift();
                            if (oldFail && oldFail.deleteAfterUpload) releaseTempQueueFile(oldFail.filePath);
                        }
                    }
                }
            })
            .finally(() => {
                driveActiveMap.delete(item.filePath);
                driveActiveUploads--;
                setImmediate(pumpDriveQueue);
            });
    }
}

async function cleanupGoogleDrive() {
    const g = nvrConfig.gdrive;
    if (!g.enabled || !g.refreshToken || !driveIndex.files.length) return { deleted: 0 };

    const maxBytes = (Number(g.maxGb || 0) > 0) ? Number(g.maxGb) * 1073741824 : 0;
    const minFreeBytes = (Number(g.minFreeMb || 0) > 0) ? Number(g.minFreeMb) * 1048576 : 0;

    let quota = null;
    try { quota = await fetchDriveAbout(true); } catch (_) {}

    let totalIndexed = driveIndex.files.reduce((acc, f) => acc + (Number(f.size) || 0), 0);
    let freeBytes = quota ? quota.freeBytes : Infinity;
    let deleted = 0;

    // Sắp xếp theo thời gian cũ nhất lên đầu (hỗ trợ cả YYYY-MM-DD_HH-MM-SS.mp4 và HH-MM-SS.mp4)
    driveIndex.files.sort((a, b) => (a.dateStr + '_' + parseClipTime(a.fileName).timeLabel).localeCompare(b.dateStr + '_' + parseClipTime(b.fileName).timeLabel));

    const token = await getDriveAccessToken();
    while (driveIndex.files.length > 0 && deleted < 100) {
        const overMax = maxBytes > 0 && totalIndexed > maxBytes;
        const underFree = minFreeBytes > 0 && freeBytes < minFreeBytes;
        if (!overMax && !underFree) break;

        const oldest = driveIndex.files.shift();
        try {
            const dr = await httpsJsonRequest(
                `https://www.googleapis.com/drive/v3/files/${encodeURIComponent(oldest.fileId)}`,
                'DELETE',
                { Authorization: `Bearer ${token}` }
            );
            if (dr.status === 204 || dr.status === 200 || dr.status === 404) {
                const sz = Number(oldest.size) || 0;
                totalIndexed = Math.max(0, totalIndexed - sz);
                if (Number.isFinite(freeBytes)) freeBytes += sz;
                deleted++;
                driveIndex.stats.cleanedCount = (driveIndex.stats.cleanedCount || 0) + 1;
                markDriveIndexDirty();
            } else {
                driveIndex.files.unshift(oldest);
                break;
            }
        } catch (e) {
            driveIndex.files.unshift(oldest);
            break;
        }
    }
    return { deleted };
}

// =============================================================================
// 5B. ĐỘNG CƠ LƯU TRỮ NAS SMB / SAMBA TRỰC TIẾP (CHỐNG ĐẦY CHỈ THƯ MỤC CAM)
// =============================================================================
let smbQuotaCache = { ts: 0, data: null };
const smbCreatedFolders = new Set();
const smbFolderLocks = new Map();
const smbQueue = [];
const smbActiveMap = new Map();
const smbFailedItems = [];
const smbRecentLog = [];
let smbActiveUploads = 0;
let lastSmbErr = '';
const smbDownloadInFlight = new Map();

(function seedSmbRecentLog() {
    try {
        if (!Array.isArray(smbIndex.files) || !smbIndex.files.length) return;
        const newest = [...smbIndex.files]
            .sort((a, b) => (b.uploadedAt || 0) - (a.uploadedAt || 0))
            .slice(0, 20);
        for (const f of newest) {
            smbRecentLog.push({
                ts: f.uploadedAt || Date.now(),
                time: getVnNowParts(f.uploadedAt || Date.now()).fullStr,
                camName: f.camName || f.camSlug || 'Camera',
                fileName: f.fileName || '',
                size: Number(f.size || 0),
                status: 'done',
                error: ''
            });
        }
    } catch (_) {}
})();

function sanitizeSmbSubDir(raw) {
    // Khóa an toàn bảo mật: luôn chuẩn hóa thành đường dẫn con hợp lệ, tuyệt đối không cho phép rỗng hoặc ".."
    const parts = String(raw || 'TBV_NVR')
        .replace(/\\/g, '/')
        .split('/')
        .map(x => x.trim().replace(/[<>:"|?*;!`$&\x00-\x1f]/g, ''))
        .filter(x => x && x !== '.' && x !== '..');
    return parts.length ? parts.join('/') : 'TBV_NVR';
}

function smbQuote(p) {
    const s = String(p || '').replace(/\\/g, '/');
    if (/[;"!\r\n`$|&]/.test(s)) throw new Error('Đường dẫn SMB chứa ký tự cấm!');
    return '"' + s + '"';
}

function runSmbClient(smbCfg, smbCmd, timeoutMs = 45000) {
    return new Promise((resolve, reject) => {
        const host = String(smbCfg?.host || '').trim();
        const share = String(smbCfg?.share || '').trim().replace(/^\/+|\/+$/g, '');
        const port = Math.max(1, Math.min(65535, parseInt(smbCfg?.port || 445, 10)));
        if (!host || !share) return reject(new Error('Chưa cấu hình IP Máy chủ SMB hoặc tên Share!'));
        if (!/^[a-zA-Z0-9._-]+$/.test(host) || !/^[a-zA-Z0-9._ -]+$/.test(share)) return reject(new Error('Host hoặc Share SMB không hợp lệ!'));

        // Ghi file auth quyền 0600 trong RAM (không truyền mật khẩu qua tham số dòng lệnh)
        const authDir = fs.existsSync('/dev/shm') ? '/dev/shm' : NVR_DATA_DIR;
        const authFile = path.join(authDir, `.tbv_smb_${process.pid}_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`);
        const authLines = [
            `username=${String(smbCfg.username || '').replace(/[\r\n]/g, '')}`,
            `password=${String(smbCfg.password || '').replace(/[\r\n]/g, '')}`
        ];
        if (smbCfg.domain) authLines.push(`domain=${String(smbCfg.domain).replace(/[\r\n]/g, '')}`);

        try {
            fs.writeFileSync(authFile, authLines.join('\n') + '\n', { encoding: 'utf8', mode: 0o600 });
        } catch (e) {
            return reject(new Error('Không tạo được file xác thực tạm SMB: ' + e.message));
        }

        const args = [`//${host}/${share}`, '-p', String(port), '-A', authFile, '-c', smbCmd];
        execFile('smbclient', args, { timeout: timeoutMs, maxBuffer: 16 * 1024 * 1024 }, (err, stdout, stderr) => {
            try { fs.unlinkSync(authFile); } catch (_) {}
            const out = String(stdout || '');
            const errStr = String(stderr || '');
            if (err) {
                if (err.code === 'ENOENT') {
                    return reject(new Error('Chưa cài smbclient trên Ubuntu! Chạy: sudo apt update && sudo apt install -y smbclient'));
                }
                const combined = (errStr + '\n' + out).trim();
                const ntErr = combined.match(/NT_STATUS_[A-Z0-9_]+/);
                return reject(new Error(ntErr ? `Lỗi SMB (${ntErr[0]})` : (combined.slice(-180) || err.message)));
            }
            resolve(out);
        });
    });
}

function parseSmbDirOutput(out) {
    const entries = [];
    let quota = null;
    const lines = String(out || '').split(/\r?\n/);
    for (const line of lines) {
        const qm = line.match(/(\d+)\s+blocks\s+of\s+size\s+(\d+)\.\s+(\d+)\s+blocks\s+available/i);
        if (qm) {
            const totalBlocks = Number(qm[1]) || 0;
            const blockSize = Number(qm[2]) || 1024;
            const availBlocks = Number(qm[3]) || 0;
            const totalBytes = totalBlocks * blockSize;
            const freeBytes = availBlocks * blockSize;
            const usedBytes = Math.max(0, totalBytes - freeBytes);
            quota = {
                ok: true,
                totalBytes,
                freeBytes,
                usedBytes,
                percent: totalBytes > 0 ? Math.round((usedBytes / totalBytes) * 100) : 0
            };
            continue;
        }
        const m = line.match(/^\s+(.+?)\s+([DAHSRN]*)\s+(\d+)\s+(Mon|Tue|Wed|Thu|Fri|Sat|Sun)\s+([A-Z][a-z]{2}\s+\d+\s+\d{2}:\d{2}:\d{2}\s+\d{4})\s*$/);
        if (m) {
            const name = m[1].trim();
            const attr = m[2] || '';
            const size = Number(m[3]) || 0;
            if (name === '.' || name === '..') continue;
            entries.push({
                name,
                isDir: attr.includes('D'),
                size,
                mtimeMs: Date.parse(m[5]) || Date.now()
            });
        }
    }
    return { entries, quota };
}

async function fetchSmbQuota(smbCfgOverride = null, force = false) {
    const cfg = smbCfgOverride || nvrConfig.storage.smb;
    if (!smbCfgOverride && !force && smbQuotaCache.data && Date.now() - smbQuotaCache.ts < 60000) {
        return smbQuotaCache.data;
    }
    const out = await runSmbClient(cfg, 'dir', 15000);
    const { quota } = parseSmbDirOutput(out);
    if (!quota) throw new Error('Kết nối SMB thành công nhưng không đọc được dung lượng share.');
    if (!smbCfgOverride) smbQuotaCache = { ts: Date.now(), data: quota };
    return quota;
}

async function ensureSmbDirPath(smbCfg, relDir) {
    const parts = String(relDir || '').replace(/\\/g, '/').split('/').filter(Boolean);
    let cur = '';
    for (const part of parts) {
        cur = cur ? `${cur}/${part}` : part;
        const key = `${smbCfg.host}/${smbCfg.share}/${cur}`;
        if (smbCreatedFolders.has(key)) continue;
        if (smbFolderLocks.has(key)) {
            await smbFolderLocks.get(key);
            continue;
        }
        const p = (async () => {
            try {
                await runSmbClient(smbCfg, `mkdir ${smbQuote(cur)}`, 15000);
            } catch (e) {
                if (!String(e.message || '').includes('OBJECT_NAME_COLLISION')) {
                    await runSmbClient(smbCfg, `cd ${smbQuote(cur)}`, 10000);
                }
            }
            smbCreatedFolders.add(key);
        })().finally(() => {
            smbFolderLocks.delete(key);
        });
        smbFolderLocks.set(key, p);
        await p;
    }
}

function pushSmbRecentLog(entry) {
    const idx = smbRecentLog.findIndex(x => x.camName === entry.camName && x.fileName === entry.fileName);
    if (idx !== -1) smbRecentLog.splice(idx, 1);
    smbRecentLog.unshift({
        ts: Date.now(),
        time: getVnNowParts().fullStr,
        camName: entry.camName || 'Camera',
        fileName: entry.fileName || '',
        size: Number(entry.size || 0),
        status: entry.status || 'done',
        error: entry.error || ''
    });
    if (smbRecentLog.length > 40) smbRecentLog.length = 40;
}

function getSmbRecentView() {
    const activeRows = Array.from(smbActiveMap.values()).map(it => ({
        ts: it.startedAt || Date.now(),
        time: getVnNowParts(it.startedAt || Date.now()).fullStr,
        camName: it.camName || 'Camera',
        fileName: it.fileName || '',
        size: Number(it.size || 0),
        status: 'uploading',
        error: ''
    }));
    const activeKeys = new Set(activeRows.map(r => `${r.camName}|${r.fileName}`));
    const rest = smbRecentLog.filter(r => !activeKeys.has(`${r.camName}|${r.fileName}`));
    return [...activeRows, ...rest].slice(0, 30);
}

async function uploadFileToSmb(item) {
    if (!fs.existsSync(item.filePath)) return null;
    const stat = fs.statSync(item.filePath);
    if (stat.size < 1024) return null;

    const smbCfg = nvrConfig.storage.smb;
    const subDir = sanitizeSmbSubDir(smbCfg.subDir);
    const camFolder = sanitizeFolderName(item.camName, item.camId);
    const remoteDir = `${subDir}/${item.dateStr}/${camFolder}`;
    const relPath = `${remoteDir}/${item.fileName}`;

    await ensureSmbDirPath(smbCfg, remoteDir);
    await runSmbClient(smbCfg, `put ${smbQuote(item.filePath)} ${smbQuote(relPath)}`, 90000);

    if (!smbIndex.files.some(f => f.relPath === relPath)) {
        smbIndex.files.push({
            relPath,
            camId: item.camId,
            camName: item.camName,
            camSlug: camFolder,
            dateStr: item.dateStr,
            fileName: item.fileName,
            size: stat.size,
            uploadedAt: Date.now()
        });
    }
    smbIndex.stats.uploadedCount = smbIndex.files.length;
    smbIndex.stats.uploadedBytes = smbIndex.files.reduce((a, b) => a + (Number(b.size) || 0), 0);
    markSmbIndexDirty();
    return { relPath, size: stat.size };
}

function enqueueSmbUpload(item) {
    if (smbQueue.some(x => x.filePath === item.filePath) || smbActiveMap.has(item.filePath)) {
        if (item.deleteAfterUpload) releaseTempQueueFile(item.filePath);
        return;
    }
    const maxQueueLen = (getEffectiveBufferMode() === 'ram') ? 75 : 250;
    if (smbQueue.length > maxQueueLen) {
        const dropped = smbQueue.shift();
        if (dropped && dropped.deleteAfterUpload) releaseTempQueueFile(dropped.filePath);
    }
    smbQueue.push(item);
    pumpSmbQueue();
}

function pumpSmbQueue() {
    if (!isSmbMode()) return;
    const maxConc = Math.max(1, Math.min(6, parseInt(nvrConfig.storage.smb.concurrency || 3, 10)));
    while (smbActiveUploads < maxConc && smbQueue.length > 0) {
        const item = smbQueue.shift();
        item.startedAt = Date.now();
        smbActiveUploads++;
        smbActiveMap.set(item.filePath, item);
        uploadFileToSmb(item)
            .then((res) => {
                lastSmbErr = '';
                if (res && res.relPath) {
                    pushSmbRecentLog({
                        camName: item.camName,
                        fileName: item.fileName,
                        size: item.size,
                        status: 'done'
                    });
                }
                if (item.deleteAfterUpload) releaseTempQueueFile(item.filePath);
            })
            .catch((err) => {
                const errMsg = (err && err.message) ? err.message : 'Lỗi ghi NAS SMB';
                lastSmbErr = errMsg;
                smbIndex.stats.errorCount = (smbIndex.stats.errorCount || 0) + 1;
                markSmbIndexDirty();
                item.retries = (item.retries || 0) + 1;
                if (item.retries <= 3 && fs.existsSync(item.filePath)) {
                    setTimeout(() => { smbQueue.push(item); pumpSmbQueue(); }, 10000 * item.retries);
                } else {
                    pushSmbRecentLog({
                        camName: item.camName,
                        fileName: item.fileName,
                        size: item.size,
                        status: 'error',
                        error: errMsg.slice(0, 100)
                    });
                    if (fs.existsSync(item.filePath)) {
                        if (!smbFailedItems.some(f => f.filePath === item.filePath)) {
                            smbFailedItems.push({ ...item, lastError: errMsg });
                        }
                        while (smbFailedItems.length > 30) {
                            const oldFail = smbFailedItems.shift();
                            if (oldFail && oldFail.deleteAfterUpload) releaseTempQueueFile(oldFail.filePath);
                        }
                    } else if (item.deleteAfterUpload) {
                        releaseTempQueueFile(item.filePath);
                    }
                }
            })
            .finally(() => {
                smbActiveMap.delete(item.filePath);
                smbActiveUploads--;
                setImmediate(pumpSmbQueue);
            });
    }
}

function isSafeSmbCameraRelPath(relPath, allowedRoots) {
    const clean = String(relPath || '').replace(/\\/g, '/').replace(/^\/+/, '');
    if (!clean || clean.includes('..') || !clean.endsWith('.mp4') || /[;"!\r\n`$|&]/.test(clean)) return false;
    for (const root of allowedRoots) {
        const prefix = root + '/';
        if (!clean.startsWith(prefix)) continue;
        const rest = clean.slice(prefix.length);
        // Bắt buộc đúng cấu trúc YYYY-MM-DD/<Tên_Cam>/<file>.mp4
        if (/^\d{4}-\d{2}-\d{2}\/[^\/]+\/[^\/]+\.mp4$/.test(rest)) return true;
    }
    return false;
}

async function cleanupSmbStorage() {
    if (!isSmbMode() || !smbIndex.files.length) return { deleted: 0, freedBytes: 0 };
    const smbCfg = nvrConfig.storage.smb;
    const subDir = sanitizeSmbSubDir(smbCfg.subDir);
    const allowedRoots = [subDir];
    if (subDir.toLowerCase() !== 'litenvr') allowedRoots.push('LiteNVR');

    const maxDaysMs = (Number(smbCfg.maxDays || 0) > 0) ? Number(smbCfg.maxDays) * 86400000 : 0;
    const maxBytes = (Number(smbCfg.maxGb || 0) > 0) ? Number(smbCfg.maxGb) * 1073741824 : 0;
    const minFreeBytes = (Number(smbCfg.minFreeGb || 0) > 0) ? Number(smbCfg.minFreeGb) * 1073741824 : 0;
    const cutoffTs = Date.now() - maxDaysMs;

    let quota = null;
    try { quota = await fetchSmbQuota(null, true); } catch (_) {}

    let totalIndexed = smbIndex.files.reduce((acc, f) => acc + (Number(f.size) || 0), 0);
    let freeBytes = quota ? quota.freeBytes : Infinity;
    let deleted = 0, freedBytes = 0;

    smbIndex.files.sort((a, b) => (a.dateStr + '_' + parseClipTime(a.fileName).timeLabel).localeCompare(b.dateStr + '_' + parseClipTime(b.fileName).timeLabel));

    const touchedDirs = new Set();
    while (smbIndex.files.length > 0 && deleted < 100) {
        const oldest = smbIndex.files[0];
        const fileDayTs = Date.parse(`${oldest.dateStr}T00:00:00+07:00`) || oldest.uploadedAt || Date.now();
        const overDays = maxDaysMs > 0 && fileDayTs < cutoffTs;
        const overMax = maxBytes > 0 && totalIndexed > maxBytes;
        const underFree = minFreeBytes > 0 && freeBytes < minFreeBytes;
        if (!overDays && !overMax && !underFree) break;

        smbIndex.files.shift();
        // Khóa bảo mật: chỉ xóa file nằm đúng trong thư mục camera YYYY-MM-DD/Cam/*.mp4
        if (!isSafeSmbCameraRelPath(oldest.relPath, allowedRoots)) continue;

        try {
            await runSmbClient(smbCfg, `del ${smbQuote(oldest.relPath)}`, 15000);
            const sz = Number(oldest.size) || 0;
            totalIndexed = Math.max(0, totalIndexed - sz);
            if (Number.isFinite(freeBytes)) freeBytes += sz;
            deleted++;
            freedBytes += sz;
            smbIndex.stats.cleanedCount = (smbIndex.stats.cleanedCount || 0) + 1;
            const dirName = oldest.relPath.slice(0, oldest.relPath.lastIndexOf('/'));
            if (dirName) touchedDirs.add(dirName);
            markSmbIndexDirty();
        } catch (e) {
            const msg = String(e.message || '');
            if (msg.includes('OBJECT_NAME_NOT_FOUND') || msg.includes('NO_SUCH_FILE')) {
                const sz = Number(oldest.size) || 0;
                totalIndexed = Math.max(0, totalIndexed - sz);
                deleted++;
                markSmbIndexDirty();
            } else {
                smbIndex.files.unshift(oldest);
                break;
            }
        }
    }

    if (deleted > 0) {
        smbIndex.stats.uploadedCount = smbIndex.files.length;
        smbIndex.stats.uploadedBytes = smbIndex.files.reduce((a, b) => a + (Number(b.size) || 0), 0);
        markSmbIndexDirty();
        for (const d of touchedDirs) {
            const hasMore = smbIndex.files.some(f => f.relPath.startsWith(d + '/'));
            if (!hasMore) {
                try { await runSmbClient(smbCfg, `rmdir ${smbQuote(d)}`, 10000); } catch (_) {}
                const parentDate = d.slice(0, d.lastIndexOf('/'));
                if (parentDate && !smbIndex.files.some(f => f.relPath.startsWith(parentDate + '/'))) {
                    try { await runSmbClient(smbCfg, `rmdir ${smbQuote(parentDate)}`, 10000); } catch (_) {}
                }
            }
        }
    }
    return { deleted, freedBytes };
}

let smbSyncState = {
    running: false,
    progressText: '',
    scannedDates: 0,
    totalDates: 0,
    foundFiles: 0,
    addedFiles: 0,
    doneAt: 0,
    error: ''
};

async function runFullSmbIndexSync(includeLiteNvr = true) {
    if (smbSyncState.running || !isSmbMode()) return;
    const smbCfg = nvrConfig.storage.smb;
    const subDir = sanitizeSmbSubDir(smbCfg.subDir);
    const rootDirs = [subDir];
    if (includeLiteNvr && subDir.toLowerCase() !== 'litenvr') rootDirs.push('LiteNVR');

    smbSyncState = {
        running: true,
        progressText: 'Đang liệt kê thư mục ngày trên NAS SMB...',
        scannedDates: 0,
        totalDates: 0,
        foundFiles: 0,
        addedFiles: 0,
        doneAt: 0,
        error: ''
    };
    try {
        const existingByPath = new Map(smbIndex.files.map(f => [f.relPath, f]));
        const dateTasks = [];
        for (const rDir of rootDirs) {
            try {
                const out = await runSmbClient(smbCfg, `cd ${smbQuote(rDir)}; dir`, 20000);
                const { entries } = parseSmbDirOutput(out);
                for (const e of entries) {
                    if (e.isDir && /^\d{4}-\d{2}-\d{2}$/.test(e.name)) {
                        dateTasks.push({ rootDir: rDir, dateStr: e.name });
                    }
                }
            } catch (_) {}
        }
        dateTasks.sort((a, b) => b.dateStr.localeCompare(a.dateStr));
        smbSyncState.totalDates = dateTasks.length;

        for (const dt of dateTasks) {
            smbSyncState.progressText = `Đang quét SMB ${dt.rootDir}/${dt.dateStr} (${smbSyncState.scannedDates + 1}/${dateTasks.length}) · ${smbSyncState.foundFiles} đoạn...`;
            let camDirs = [];
            try {
                const cOut = await runSmbClient(smbCfg, `cd ${smbQuote(`${dt.rootDir}/${dt.dateStr}`)}; dir`, 20000);
                camDirs = parseSmbDirOutput(cOut).entries.filter(e => e.isDir);
            } catch (_) { continue; }

            for (const cd of camDirs) {
                const matchedCam = matchCameraByFolderName(cd.name);
                let files = [];
                try {
                    const fOut = await runSmbClient(smbCfg, `cd ${smbQuote(`${dt.rootDir}/${dt.dateStr}/${cd.name}`)}; dir`, 25000);
                    files = parseSmbDirOutput(fOut).entries.filter(e => !e.isDir && e.name.endsWith('.mp4'));
                } catch (_) { continue; }

                for (const fl of files) {
                    smbSyncState.foundFiles++;
                    const relPath = `${dt.rootDir}/${dt.dateStr}/${cd.name}/${fl.name}`;
                    const prev = existingByPath.get(relPath);
                    if (prev) {
                        if (matchedCam && prev.camId !== matchedCam.id) {
                            prev.camId = matchedCam.id;
                            prev.camName = matchedCam.name;
                        }
                        continue;
                    }
                    const rec = {
                        relPath,
                        camId: matchedCam ? matchedCam.id : ('ext_' + normalizeCamKey(cd.name)),
                        camName: matchedCam ? matchedCam.name : cd.name,
                        camSlug: cd.name,
                        dateStr: dt.dateStr,
                        fileName: fl.name,
                        size: fl.size,
                        uploadedAt: fl.mtimeMs
                    };
                    smbIndex.files.push(rec);
                    existingByPath.set(relPath, rec);
                    smbSyncState.addedFiles++;
                }
            }
            smbSyncState.scannedDates++;
        }

        smbIndex.stats.uploadedCount = smbIndex.files.length;
        smbIndex.stats.uploadedBytes = smbIndex.files.reduce((a, b) => a + (Number(b.size) || 0), 0);
        markSmbIndexDirty();
        await flushSmbIndexAsync();
        smbSyncState.progressText = `✅ Đồng bộ SMB xong ${dateTasks.length} ngày · Tổng ${smbIndex.files.length} đoạn (+${smbSyncState.addedFiles})!`;
        smbSyncState.doneAt = Date.now();
        addAudit('smb', `Đồng bộ chỉ mục SMB xong: tổng ${smbIndex.files.length} đoạn (+${smbSyncState.addedFiles})`);
    } catch (e) {
        smbSyncState.error = e.message || 'Lỗi đồng bộ NAS SMB';
        smbSyncState.progressText = '❌ ' + smbSyncState.error;
    } finally {
        smbSyncState.running = false;
    }
}

const daySmbSyncCache = new Map();
async function syncSmbDayForCamera(cam, dateStr, force = false) {
    if (!isSmbMode()) return 0;
    const key = `${cam.id}|${dateStr}`;
    if (!force && Date.now() - (daySmbSyncCache.get(key) || 0) < 60000) return 0;
    daySmbSyncCache.set(key, Date.now());

    const smbCfg = nvrConfig.storage.smb;
    const subDir = sanitizeSmbSubDir(smbCfg.subDir);
    const roots = [subDir];
    if (subDir.toLowerCase() !== 'litenvr') roots.push('LiteNVR');
    const camKey = normalizeCamKey(cam.name);
    const existingSet = new Set(smbIndex.files.map(f => f.relPath));
    let added = 0;

    for (const rDir of roots) {
        try {
            const cOut = await runSmbClient(smbCfg, `cd ${smbQuote(`${rDir}/${dateStr}`)}; dir`, 12000);
            const camDirs = parseSmbDirOutput(cOut).entries.filter(e => e.isDir && normalizeCamKey(e.name) === camKey);
            for (const cd of camDirs) {
                const fOut = await runSmbClient(smbCfg, `cd ${smbQuote(`${rDir}/${dateStr}/${cd.name}`)}; dir`, 15000);
                const files = parseSmbDirOutput(fOut).entries.filter(e => !e.isDir && e.name.endsWith('.mp4'));
                for (const fl of files) {
                    const relPath = `${rDir}/${dateStr}/${cd.name}/${fl.name}`;
                    if (existingSet.has(relPath)) continue;
                    existingSet.add(relPath);
                    smbIndex.files.push({
                        relPath,
                        camId: cam.id,
                        camName: cam.name,
                        camSlug: cd.name,
                        dateStr,
                        fileName: fl.name,
                        size: fl.size,
                        uploadedAt: fl.mtimeMs
                    });
                    added++;
                }
            }
        } catch (_) {}
    }
    if (added > 0) {
        smbIndex.stats.uploadedCount = smbIndex.files.length;
        smbIndex.stats.uploadedBytes = smbIndex.files.reduce((a, b) => a + (Number(b.size) || 0), 0);
        markSmbIndexDirty();
    }
    return added;
}

async function downloadSmbFileToCache(relPath) {
    const cleanRel = String(relPath || '').replace(/\\/g, '/').replace(/^\/+/, '');
    const allowedRoots = [sanitizeSmbSubDir(nvrConfig.storage?.smb?.subDir), 'LiteNVR'].filter(Boolean);
    if (!cleanRel || cleanRel.includes('..') || !cleanRel.endsWith('.mp4') || !isSafeSmbCameraRelPath(cleanRel, allowedRoots)) {
        throw new Error('Đường dẫn file SMB không hợp lệ');
    }
    if (!smbIndex.files.some(f => f.relPath === cleanRel)) {
        throw new Error('File SMB không thuộc chỉ mục NVR');
    }
    const cacheDir = getPlayCacheDir();
    const key = crypto.createHash('md5').update(cleanRel).digest('hex');
    const cacheFile = path.join(cacheDir, `smb_${key}.mp4`);
    if (fs.existsSync(cacheFile) && fs.statSync(cacheFile).size > 1024) return cacheFile;
    if (smbDownloadInFlight.has(cacheFile)) return smbDownloadInFlight.get(cacheFile);

    prunePlayCache(cacheDir, getEffectiveBufferMode() === 'ram' ? 180 * 1048576 : 700 * 1048576);

    const p = (async () => {
        const tmpFile = `${cacheFile}.tmp.${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
        try {
            await runSmbClient(nvrConfig.storage.smb, `get ${smbQuote(cleanRel)} ${smbQuote(tmpFile)}`, 60000);
            if (!fs.existsSync(tmpFile) || fs.statSync(tmpFile).size < 1024) {
                throw new Error('File tải từ SMB bị rỗng hoặc lỗi');
            }
            fs.renameSync(tmpFile, cacheFile);
            return cacheFile;
        } catch (e) {
            try { if (fs.existsSync(tmpFile)) fs.unlinkSync(tmpFile); } catch (_) {}
            throw e;
        }
    })().finally(() => {
        smbDownloadInFlight.delete(cacheFile);
    });

    smbDownloadInFlight.set(cacheFile, p);
    return p;
}

// =============================================================================
// 6. TỰ ĐỘNG DỌN Ổ CỨNG NỘI BỘ (KHI BẬT LƯU Ổ CỨNG)
// =============================================================================
let lastDiskAlertTs = 0;
function scanLocalRecordingsAll() {
    const base = nvrConfig.storage.localPath;
    if (!base || !fs.existsSync(base)) return [];
    const results = [];
    let dateDirs = [];
    try { dateDirs = fs.readdirSync(base).filter(d => /^\d{4}-\d{2}-\d{2}$/.test(d)).sort(); } catch (_) { return []; }
    for (const d of dateDirs) {
        const dPath = path.join(base, d);
        let camDirs = [];
        try { camDirs = fs.readdirSync(dPath); } catch (_) { continue; }
        for (const c of camDirs) {
            const cPath = path.join(dPath, c);
            let stC;
            try { stC = fs.statSync(cPath); } catch (_) { continue; }
            if (!stC.isDirectory()) continue;
            let files = [];
            try { files = fs.readdirSync(cPath).filter(f => f.endsWith('.mp4')).sort(); } catch (_) { continue; }
            for (const f of files) {
                const full = path.join(cPath, f);
                try {
                    const st = fs.statSync(full);
                    results.push({ full, dateStr: d, camSlug: c, fileName: f, size: st.size, mtimeMs: st.mtimeMs });
                } catch (_) {}
            }
        }
    }
    return results;
}

async function scanLocalRecordingsAllAsync() {
    const base = nvrConfig.storage.localPath;
    if (!base || !fs.existsSync(base)) return [];
    const results = [];
    let dateDirs = [];
    try { dateDirs = (await fs.promises.readdir(base)).filter(d => /^\d{4}-\d{2}-\d{2}$/.test(d)).sort(); } catch (_) { return []; }
    let ticks = 0;
    for (const d of dateDirs) {
        const dPath = path.join(base, d);
        let camDirs = [];
        try { camDirs = await fs.promises.readdir(dPath); } catch (_) { continue; }
        for (const c of camDirs) {
            const cPath = path.join(dPath, c);
            let stC;
            try { stC = await fs.promises.stat(cPath); } catch (_) { continue; }
            if (!stC.isDirectory()) continue;
            let files = [];
            try { files = (await fs.promises.readdir(cPath)).filter(f => f.endsWith('.mp4')).sort(); } catch (_) { continue; }
            for (const f of files) {
                const full = path.join(cPath, f);
                try {
                    const st = await fs.promises.stat(full);
                    results.push({ full, dateStr: d, camSlug: c, fileName: f, size: st.size, mtimeMs: st.mtimeMs });
                } catch (_) {}
                if ((++ticks % 100) === 0) await new Promise(r => setImmediate(r));
            }
        }
    }
    return results;
}

function removeEmptyDirs(base) {
    if (!base || !fs.existsSync(base)) return;
    try {
        for (const d of fs.readdirSync(base)) {
            if (!/^\d{4}-\d{2}-\d{2}$/.test(d)) continue;
            const dPath = path.join(base, d);
            for (const c of fs.readdirSync(dPath)) {
                const cPath = path.join(dPath, c);
                try {
                    if (fs.statSync(cPath).isDirectory() && fs.readdirSync(cPath).length === 0) fs.rmdirSync(cPath);
                } catch (_) {}
            }
            try {
                if (fs.readdirSync(dPath).length === 0) fs.rmdirSync(dPath);
            } catch (_) {}
        }
    } catch (_) {}
}

let _localCleanupBusy = false;
async function cleanupLocalStorage() {
    const s = nvrConfig.storage;
    if (_localCleanupBusy || !s.localEnabled || !s.localPath || !isExternalMountAvailable()) {
        return { deleted: 0, freedBytes: 0 };
    }
    _localCleanupBusy = true;
    try {
    const all = await scanLocalRecordingsAllAsync();
    all.sort((a, b) => (a.dateStr + '_' + parseClipTime(a.fileName).timeLabel).localeCompare(b.dateStr + '_' + parseClipTime(b.fileName).timeLabel));

    let totalSize = all.reduce((acc, x) => acc + x.size, 0);
    let disk = getDiskStatSync(s.localPath);
    let freeBytes = disk.freeBytes;
    const totalDiskBytes = disk.totalBytes || 1;

    const maxDaysMs = (Number(s.maxDays || 0) > 0) ? Number(s.maxDays) * 86400000 : 0;
    const maxBytes = (Number(s.maxGb || 0) > 0) ? Number(s.maxGb) * 1073741824 : 0;
    const minFreeBytes = (Number(s.minFreeGb || 0) > 0) ? Number(s.minFreeGb) * 1073741824 : 0;
    const maxDiskPct = (Number(s.maxDiskPercent || 0) > 0) ? Number(s.maxDiskPercent) : 0;
    const cutoffTs = Date.now() - maxDaysMs;

    let deleted = 0, freedBytes = 0;
    for (const item of all) {
        const fileDayTs = Date.parse(`${item.dateStr}T00:00:00+07:00`) || item.mtimeMs;
        const usedPct = ((totalDiskBytes - freeBytes) / totalDiskBytes) * 100;

        const overDays = maxDaysMs > 0 && fileDayTs < cutoffTs;
        const overMaxGb = maxBytes > 0 && totalSize > maxBytes;
        const underFreeGb = minFreeBytes > 0 && disk.ok && freeBytes < minFreeBytes;
        const overPct = maxDiskPct > 0 && disk.ok && usedPct > maxDiskPct;

        if (!overDays && !overMaxGb && !underFreeGb && !overPct) break;
        try {
            await fs.promises.unlink(item.full);
            deleted++;
            freedBytes += item.size;
            totalSize = Math.max(0, totalSize - item.size);
            freeBytes += item.size;
        } catch (_) {}
    }
    if (deleted > 0) {
        removeEmptyDirs(s.localPath);
        localStats.cleanedCount = (localStats.cleanedCount || 0) + deleted;
        localStats.savedCount = Math.max(0, all.length - deleted);
        localStats.savedBytes = Math.max(0, totalSize);
        localStats.lastScanTs = Date.now();
    }

    // Dọn cache xem lại theo đúng vùng đệm đang dùng
    prunePlayCache(PLAY_CACHE_DIR, 600 * 1048576);
    prunePlayCache(RAM_PLAY_CACHE_DIR, 200 * 1048576);
    if (isExternalMountAvailable()) {
        prunePlayCache(path.join(nvrConfig.storage.localPath, '.tbv_tmp', 'play_cache'), 800 * 1048576);
    }

    // Cảnh báo Telegram nếu ổ đĩa vẫn vượt ngưỡng
    const diskAfter = getDiskStatSync(s.localPath);
    if (diskAfter.ok && nvrConfig.notify.telegramEnabled && nvrConfig.notify.alertDisk) {
        const warnPct = Number(nvrConfig.notify.diskWarnPct || 85);
        const critPct = Number(nvrConfig.notify.diskCritPct || 95);
        if (diskAfter.percent >= warnPct && (Date.now() - lastDiskAlertTs > 3600000)) {
            lastDiskAlertTs = Date.now();
            const icon = diskAfter.percent >= critPct ? '🔥 NGUY HIỂM' : '⚠️ CẢNH BÁO';
            sendTelegramAlert(`${icon} [TBV NVR] Ổ đĩa lưu camera đã dùng ${diskAfter.percent}% (còn trống ${(diskAfter.freeBytes / 1073741824).toFixed(1)} GB)`).catch(() => {});
        }
    }
    return { deleted, freedBytes };
    } finally {
        _localCleanupBusy = false;
    }
}

setInterval(() => {
    cleanupLocalStorage().catch(() => {});
    cleanupSmbStorage().catch(() => {});
    cleanupGoogleDrive().catch(() => {});
}, 15 * 60 * 1000);

// Dọn định kỳ bộ đệm xem lại trên RAM & các file ghép xuất đã cũ quá 30 phút
setInterval(() => {
    prunePlayCache(RAM_PLAY_CACHE_DIR, 200 * 1048576);
    cleanupOldExports();
}, 60 * 1000);

// =============================================================================
// 7. QUÉT CAMERA LAN (CỔNG 554 RTSP + ONVIF UDP) & KIỂM TRA LUỒNG FFPROBE
// =============================================================================
function checkTcpPort(ip, port, timeoutMs = 450) {
    return new Promise((resolve) => {
        const sock = new net.Socket();
        let done = false;
        const finish = (ok) => {
            if (done) return;
            done = true;
            try { sock.destroy(); } catch (_) {}
            resolve(ok);
        };
        sock.setTimeout(timeoutMs);
        sock.once('connect', () => finish(true));
        sock.once('timeout', () => finish(false));
        sock.once('error', () => finish(false));
        sock.connect(port, ip);
    });
}

function discoverOnvifUdp(timeoutMs = 2200) {
    return new Promise((resolve) => {
        const found = new Map();
        const sock = dgram.createSocket({ type: 'udp4', reuseAddr: true });
        const uuid = crypto.randomUUID ? crypto.randomUUID() : String(Date.now());
        const probe = Buffer.from(
            `<?xml version="1.0" encoding="UTF-8"?>` +
            `<e:Envelope xmlns:e="http://www.w3.org/2003/05/soap-envelope" xmlns:w="http://schemas.xmlsoap.org/ws/2004/08/addressing" xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery" xmlns:dn="http://www.onvif.org/ver10/network/wsdl">` +
            `<e:Header><w:MessageID>uuid:${uuid}</w:MessageID><w:To>urn:schemas-xmlsoap-org:ws:2005:04:discovery</w:To><w:Action>http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</w:Action></e:Header>` +
            `<e:Body><d:Probe><d:Types>dn:NetworkVideoTransmitter</d:Types></d:Probe></e:Body></e:Envelope>`
        );
        sock.on('message', (msg, rinfo) => {
            const txt = msg.toString('utf8');
            const mHw = txt.match(/onvif:\/\/www\.onvif\.org\/hardware\/([^\s<]+)/i);
            const mName = txt.match(/onvif:\/\/www\.onvif\.org\/name\/([^\s<]+)/i);
            found.set(rinfo.address, {
                ip: rinfo.address,
                onvif: true,
                rtsp554: true,
                model: decodeURIComponent((mHw && mHw[1]) || (mName && mName[1]) || 'ONVIF Camera')
            });
        });
        sock.on('error', () => { try { sock.close(); } catch (_) {} resolve([]); });
        sock.bind(0, () => {
            try { sock.send(probe, 0, probe.length, 3702, '239.255.255.250'); } catch (_) {}
            setTimeout(() => {
                try { sock.close(); } catch (_) {}
                resolve(Array.from(found.values()));
            }, timeoutMs);
        });
    });
}

function detectDefaultLanCidr() {
    try {
        const ifaces = os.networkInterfaces();
        for (const list of Object.values(ifaces)) {
            for (const info of (list || [])) {
                if (info && info.family === 'IPv4' && !info.internal && !info.address.startsWith('172.30.') && !info.address.startsWith('169.254.')) {
                    const parts = info.address.split('.');
                    if (parts.length === 4) return `${parts[0]}.${parts[1]}.${parts[2]}.0/24`;
                }
            }
        }
    } catch (_) {}
    return '192.168.1.0/24';
}
const DEFAULT_SCAN_CIDR = detectDefaultLanCidr();

async function scanNetworkForCameras(cidr = DEFAULT_SCAN_CIDR) {
    const m = String(cidr || DEFAULT_SCAN_CIDR).trim().match(/^(\d+\.\d+\.\d+)\.(\d+)(?:\/24)?$/);
    const prefix = m ? m[1] : DEFAULT_SCAN_CIDR.split('.').slice(0, 3).join('.');
    const [onvifList, portHits] = await Promise.all([
        discoverOnvifUdp(2000),
        (async () => {
            const hits = [];
            const ips = [];
            for (let i = 1; i <= 254; i++) ips.push(`${prefix}.${i}`);
            const batchSize = 40;
            for (let i = 0; i < ips.length; i += batchSize) {
                const batch = ips.slice(i, i + batchSize);
                const res = await Promise.all(batch.map(async (ip) => {
                    const ok554 = await checkTcpPort(ip, 554, 420);
                    return ok554 ? { ip, rtsp554: true, onvif: false, model: 'Camera RTSP (554)' } : null;
                }));
                for (const r of res) if (r) hits.push(r);
            }
            return hits;
        })()
    ]);

    const merged = new Map();
    for (const item of portHits) merged.set(item.ip, item);
    for (const item of onvifList) merged.set(item.ip, { ...(merged.get(item.ip) || {}), ...item });
    return Array.from(merged.values()).sort((a, b) => {
        const na = Number(a.ip.split('.').pop());
        const nb = Number(b.ip.split('.').pop());
        return na - nb;
    });
}

function isValidRtspUrl(s) {
    return /^rtsps?:\/\/[^\s]+$/i.test(String(s || '').trim());
}

function pipeFileSafe(res, rs) {
    rs.on('error', () => {
        if (!res.headersSent) res.writeHead(404);
        if (!res.writableEnded) res.end();
    });
    res.on('close', () => {
        if (!res.writableEnded) rs.destroy();
    });
    rs.pipe(res);
}

function probeRtspStream(rtspUrl) {
    if (!isValidRtspUrl(rtspUrl)) {
        return Promise.resolve({ ok: false, message: 'URL camera phải bắt đầu bằng rtsp:// hoặc rtsps://' });
    }
    return new Promise((resolve) => {
        execFile('ffprobe', [
            '-v', 'quiet', '-print_format', 'json',
            '-show_streams', '-rtsp_transport', 'tcp',
            rtspUrl
        ], { timeout: 10000 }, (err, stdout) => {
            if (err) return resolve({ ok: false, message: 'Không kết nối được luồng RTSP (kiểm tra IP, mật khẩu hoặc cổng 554)' });
            try {
                const parsed = JSON.parse(stdout || '{}');
                const v = (parsed.streams || []).find(s => s.codec_type === 'video');
                const a = (parsed.streams || []).find(s => s.codec_type === 'audio');
                if (!v) return resolve({ ok: false, message: 'Không tìm thấy luồng hình ảnh!' });
                resolve({
                    ok: true,
                    videoCodec: v.codec_name || 'unknown',
                    width: v.width || 0,
                    height: v.height || 0,
                    audioCodec: a ? a.codec_name : 'none'
                });
            } catch (e) {
                resolve({ ok: false, message: 'Dữ liệu luồng không hợp lệ' });
            }
        });
    });
}

// =============================================================================
// 8. API HTTP SERVER (CHỈ NGHE 127.0.0.1:3033 — PROXY TỪ SERVER.JS)
// =============================================================================
function readBodyJson(req) {
    return new Promise((resolve) => {
        let raw = '';
        req.on('data', c => { raw += c; if (raw.length > 12 * 1024 * 1024) req.destroy(); });
        req.on('end', () => {
            try { resolve(raw ? JSON.parse(raw) : {}); } catch (_) { resolve({}); }
        });
        req.on('error', () => resolve({}));
    });
}

function sendJson(res, obj, status = 200) {
    const buf = Buffer.from(JSON.stringify(obj), 'utf8');
    res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8', 'Content-Length': buf.length });
    res.end(buf);
}

function streamVideoWithRange(req, res, filePath, downloadName = null) {
    if (!fs.existsSync(filePath)) return sendJson(res, { success: false, message: 'Không tìm thấy file video!' }, 404);
    const stat = fs.statSync(filePath);
    const total = stat.size;
    const headers = {
        'Content-Type': 'video/mp4',
        'Accept-Ranges': 'bytes',
        'X-Accel-Buffering': 'no'
    };
    if (downloadName) {
        headers['Content-Disposition'] = `attachment; filename="${downloadName.replace(/[^a-zA-Z0-9._-]/g, '_')}"`;
    }
    const range = req.headers.range;
    if (range) {
        const m = range.match(/bytes=(\d*)-(\d*)/);
        const start = m && m[1] ? parseInt(m[1], 10) : 0;
        const end = m && m[2] ? Math.min(total - 1, parseInt(m[2], 10)) : total - 1;
        if (start >= total || start > end) {
            res.writeHead(416, { 'Content-Range': `bytes */${total}` });
            return res.end();
        }
        headers['Content-Range'] = `bytes ${start}-${end}/${total}`;
        headers['Content-Length'] = end - start + 1;
        res.writeHead(206, headers);
        pipeFileSafe(res, fs.createReadStream(filePath, { start, end }));
    } else {
        headers['Content-Length'] = total;
        res.writeHead(200, headers);
        pipeFileSafe(res, fs.createReadStream(filePath));
    }
}

const fileCodecCache = new Map(); // filePath -> { codec, pixFmt }
const playbackTranscodeInFlight = new Map(); // outPath -> Promise<outPath>
const driveDownloadInFlight = new Map(); // safeId -> Promise<cacheFile>

function probeVideoFile(filePath) {
    if (fileCodecCache.has(filePath)) return Promise.resolve(fileCodecCache.get(filePath));
    return new Promise((resolve) => {
        execFile('ffprobe', [
            '-v', 'quiet', '-print_format', 'json',
            '-select_streams', 'v:0',
            '-show_entries', 'stream=codec_name,pix_fmt',
            filePath
        ], { timeout: 6000 }, (err, stdout) => {
            if (err) return resolve({ codec: 'unknown', pixFmt: '' });
            try {
                const j = JSON.parse(stdout || '{}');
                const s = (j.streams && j.streams[0]) || {};
                const res = {
                    codec: String(s.codec_name || 'unknown').toLowerCase(),
                    pixFmt: String(s.pix_fmt || '').toLowerCase()
                };
                if (fileCodecCache.size > 500) fileCodecCache.clear();
                fileCodecCache.set(filePath, res);
                resolve(res);
            } catch (_) {
                resolve({ codec: 'unknown', pixFmt: '' });
            }
        });
    });
}

function isBrowserSafeH264(info) {
    if (!info || info.codec !== 'h264') return false;
    return !info.pixFmt || info.pixFmt === 'yuv420p' || info.pixFmt === 'yuvj420p';
}

function getH264CachePath(srcFile) {
    const st = fs.statSync(srcFile);
    const key = crypto.createHash('md5').update(`${srcFile}|${st.size}|${Math.floor(st.mtimeMs)}`).digest('hex');
    return path.join(getPlayCacheDir(), `h264cqp18_${key}.mp4`);
}

// Chuyển tag HEVC sang hvc1 không mã hóa lại (mất ~0.05s, 0% CPU) cho iPhone/Safari xem trực tiếp siêu nhanh
function ensureHvc1RemuxCache(srcFile) {
    const st = fs.statSync(srcFile);
    const key = crypto.createHash('md5').update(`hvc1|${srcFile}|${st.size}|${Math.floor(st.mtimeMs)}`).digest('hex');
    const outFile = path.join(getPlayCacheDir(), `hvc1_${key}.mp4`);
    if (fs.existsSync(outFile) && fs.statSync(outFile).size > 4096) return Promise.resolve(outFile);
    if (playbackTranscodeInFlight.has(outFile)) return playbackTranscodeInFlight.get(outFile);

    const p = new Promise((resolve, reject) => {
        const tmpFile = `${outFile}.tmp.${Date.now()}.mp4`;
        const ff = spawn('ffmpeg', [
            '-hide_banner', '-loglevel', 'error', '-y',
            '-i', srcFile,
            '-map', '0:v:0', '-map', '0:a:0?',
            '-c:v', 'copy', '-tag:v', 'hvc1',
            '-c:a', 'copy',
            '-movflags', '+faststart',
            tmpFile
        ], { stdio: ['ignore', 'ignore', 'pipe'] });
        let errTxt = '';
        ff.stderr.on('data', c => { errTxt += c.toString('utf8'); });
        ff.on('exit', (code) => {
            if (code === 0 && fs.existsSync(tmpFile) && fs.statSync(tmpFile).size > 1024) {
                try { fs.renameSync(tmpFile, outFile); resolve(outFile); } catch (e) { reject(e); }
            } else {
                try { fs.unlinkSync(tmpFile); } catch (_) {}
                reject(new Error(`Remux hvc1 thất bại: ${errTxt.slice(-120) || code}`));
            }
        });
        ff.on('error', reject);
    }).finally(() => {
        playbackTranscodeInFlight.delete(outFile);
    });

    playbackTranscodeInFlight.set(outFile, p);
    return p;
}

// Chuyển mã đệm H.264 siêu nhanh (ưu tiên GPU Intel VAAPI gắn lõi, tự lùi CPU libx264 nếu lỗi)
function runH264PlaybackFfmpeg(srcFile, tmpFile, threads, useVaapi) {
    return new Promise((resolve, reject) => {
        const args = useVaapi ? [
            '-hide_banner', '-loglevel', 'error', '-y',
            '-vaapi_device', VAAPI_DEVICE,
            '-hwaccel', 'vaapi', '-hwaccel_output_format', 'vaapi',
            '-i', srcFile,
            '-map', '0:v:0', '-map', '0:a:0?',
            '-vf', 'format=nv12|vaapi,hwupload',
            '-c:v', 'h264_vaapi', '-rc_mode', 'CQP', '-qp', '18',
            '-c:a', 'aac', '-b:a', '64k',
            '-movflags', '+faststart',
            tmpFile
        ] : [
            '-hide_banner', '-loglevel', 'error', '-y',
            '-i', srcFile,
            '-map', '0:v:0', '-map', '0:a:0?',
            '-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '27',
            '-pix_fmt', 'yuv420p', '-vf', 'scale=-2:min(ih\\,576)',
            '-threads', String(threads),
            '-c:a', 'aac', '-b:a', '64k',
            '-movflags', '+faststart',
            tmpFile
        ];
        const ff = spawn('ffmpeg', args, { stdio: ['ignore', 'ignore', 'pipe'] });
        let errTxt = '';
        ff.stderr.on('data', c => { errTxt += c.toString('utf8'); });
        ff.on('exit', (code) => {
            if (code === 0 && fs.existsSync(tmpFile) && fs.statSync(tmpFile).size > 1024) {
                resolve();
            } else {
                try { if (fs.existsSync(tmpFile)) fs.unlinkSync(tmpFile); } catch (_) {}
                reject(new Error(`Lỗi chuyển mã H.264 xem lại: ${errTxt.slice(-150) || code}`));
            }
        });
        ff.on('error', reject);
    });
}

function ensureH264PlaybackCache(srcFile, threads = 2) {
    const outFile = getH264CachePath(srcFile);
    if (fs.existsSync(outFile) && fs.statSync(outFile).size > 4096) return Promise.resolve(outFile);
    if (playbackTranscodeInFlight.has(outFile)) return playbackTranscodeInFlight.get(outFile);

    const p = (async () => {
        const tmpFile = `${outFile}.tmp.${Date.now()}.mp4`;
        if (isVaapiAvailable()) {
            try {
                await runH264PlaybackFfmpeg(srcFile, tmpFile, threads, true);
                fs.renameSync(tmpFile, outFile);
                return outFile;
            } catch (vaErr) {
                console.warn('[TBV-NVR][VAAPI PlaybackCache fallback -> CPU]', vaErr && vaErr.message ? vaErr.message : vaErr);
                try { if (fs.existsSync(tmpFile)) fs.unlinkSync(tmpFile); } catch (__) {}
            }
        }
        await runH264PlaybackFfmpeg(srcFile, tmpFile, threads, false);
        fs.renameSync(tmpFile, outFile);
        return outFile;
    })().finally(() => {
        playbackTranscodeInFlight.delete(outFile);
    });

    playbackTranscodeInFlight.set(outFile, p);
    return p;
}

// Phát luồng fMP4 H.264 trực tiếp (ưu tiên GPU Intel VAAPI, tự lùi CPU nếu byte đầu lỗi)
function streamH264PlaybackInstant(req, res, srcFile) {
    let activeProc = null;
    let clientClosed = false;
    let headersSent = false;

    const killActive = () => {
        clientClosed = true;
        if (activeProc) {
            try { activeProc.kill('SIGTERM'); } catch (_) {}
            activeProc = null;
        }
    };
    req.on('close', killActive);
    res.on('close', () => { if (!res.writableEnded) killActive(); });

    const startStream = (useVaapi) => {
        if (clientClosed) return;
        const args = useVaapi ? [
            '-hide_banner', '-loglevel', 'error',
            '-vaapi_device', VAAPI_DEVICE,
            '-hwaccel', 'vaapi', '-hwaccel_output_format', 'vaapi',
            '-i', srcFile,
            '-map', '0:v:0', '-map', '0:a:0?',
            '-vf', 'format=nv12|vaapi,hwupload',
            '-c:v', 'h264_vaapi', '-rc_mode', 'CQP', '-qp', '18',
            '-c:a', 'aac', '-b:a', '64k',
            '-movflags', 'frag_keyframe+empty_moov+default_base_moof',
            '-f', 'mp4', 'pipe:1'
        ] : [
            '-hide_banner', '-loglevel', 'error',
            '-i', srcFile,
            '-map', '0:v:0', '-map', '0:a:0?',
            '-c:v', 'libx264', '-preset', 'ultrafast', '-tune', 'zerolatency', '-crf', '27',
            '-pix_fmt', 'yuv420p', '-vf', 'scale=-2:min(ih\\,576)',
            '-threads', '2',
            '-c:a', 'aac', '-b:a', '64k',
            '-movflags', 'frag_keyframe+empty_moov+default_base_moof',
            '-f', 'mp4', 'pipe:1'
        ];
        const ff = spawn('ffmpeg', args, { stdio: ['ignore', 'pipe', 'pipe'] });
        activeProc = ff;
        let gotData = false;
        let errTxt = '';
        ff.stderr.on('data', c => { errTxt += c.toString('utf8'); });

        ff.stdout.on('data', (chunk) => {
            if (clientClosed) return;
            if (!gotData) {
                gotData = true;
                headersSent = true;
                res.writeHead(200, {
                    'Content-Type': 'video/mp4',
                    'Cache-Control': 'no-store',
                    'X-Accel-Buffering': 'no'
                });
            }
            if (!res.writableEnded) res.write(chunk);
        });
        ff.stdout.on('end', () => {
            if (gotData && !res.writableEnded) res.end();
        });
        ff.on('exit', (code) => {
            if (activeProc === ff) activeProc = null;
            if (clientClosed) return;
            if (!gotData && useVaapi) {
                console.warn(`[TBV-NVR][VAAPI InstantStream fallback -> CPU] code=${code} err=${errTxt.trim().slice(-180)}`);
                return startStream(false);
            }
            if (!headersSent && !res.writableEnded) {
                sendJson(res, { success: false, message: `Lỗi phát luồng H.264 (code ${code})` }, 500);
            } else if (!res.writableEnded) {
                res.end();
            }
        });
        ff.on('error', () => {
            if (activeProc === ff) activeProc = null;
            if (!clientClosed && !gotData && useVaapi) startStream(false);
        });
    };

    startStream(isVaapiAvailable());
}

async function downloadDriveFileToCache(fileId) {
    const safeId = String(fileId || '').replace(/[^a-zA-Z0-9_-]/g, '');
    if (!safeId) throw new Error('Mã file Drive không hợp lệ');
    if (!driveIndex.files.some(f => f.fileId === safeId)) throw new Error('File Drive không thuộc chỉ mục NVR');
    const cacheDir = getPlayCacheDir();
    prunePlayCache(cacheDir, getEffectiveBufferMode() === 'ram' ? 180 * 1048576 : 700 * 1048576);
    const cacheFile = path.join(cacheDir, `${safeId}.mp4`);
    if (fs.existsSync(cacheFile) && fs.statSync(cacheFile).size > 1024) return cacheFile;
    if (driveDownloadInFlight.has(safeId)) return driveDownloadInFlight.get(safeId);

    const p = (async () => {
        const token = await getDriveAccessToken();
        const tmpFile = `${cacheFile}.tmp.${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
        await new Promise((resolve, reject) => {
            const urlStr = `https://www.googleapis.com/drive/v3/files/${encodeURIComponent(safeId)}?alt=media`;
            const u = new URL(urlStr);
            const req = https.request({
                hostname: u.hostname,
                path: u.pathname + u.search,
                method: 'GET',
                headers: { Authorization: `Bearer ${token}` },
                agent: gdriveKeepAliveAgent,
                timeout: 120000
            }, (res) => {
                if (res.statusCode !== 200) {
                    res.resume();
                    return reject(new Error(`Không tải được video từ Drive (HTTP ${res.statusCode})`));
                }
                const ws = fs.createWriteStream(tmpFile);
                res.pipe(ws);
                ws.on('finish', () => {
                    ws.close(() => {
                        try { fs.renameSync(tmpFile, cacheFile); resolve(); } catch (e) { reject(e); }
                    });
                });
                ws.on('error', (err) => {
                    try { fs.unlinkSync(tmpFile); } catch (_) {}
                    reject(err);
                });
            });
            req.on('timeout', () => {
                req.destroy();
                try { fs.unlinkSync(tmpFile); } catch (_) {}
                reject(new Error('Tải từ Drive bị timeout'));
            });
            req.on('error', (err) => {
                try { fs.unlinkSync(tmpFile); } catch (_) {}
                reject(err);
            });
            req.end();
        });
        return cacheFile;
    })().finally(() => {
        driveDownloadInFlight.delete(safeId);
    });

    driveDownloadInFlight.set(safeId, p);
    return p;
}

function maskConfigForUi(isAdmin = true) {
    const g = nvrConfig.gdrive;
    const n = nvrConfig.notify;
    return {
        cameras: nvrConfig.cameras.map(c => ({
            ...c,
            ...(isAdmin ? {} : { rtspMain: '', rtspSub: '' }),
            runtime: {
                status: camRuntime[c.id]?.status || 'idle',
                lastSegmentTs: camRuntime[c.id]?.lastSegmentTs || 0,
                lastErr: camRuntime[c.id]?.lastErr || '',
                codecMain: camCodecCache[c.id]?.mainCodec || c.codecMain || '',
                codecSub: camCodecCache[c.id]?.subCodec || c.codecSub || '',
                liveMode: liveHlsWorkers[c.id]?.mode || ''
            }
        })),
        storage: {
            ...nvrConfig.storage,
            effectiveBufferMode: getEffectiveBufferMode(),
            smb: {
                ...(nvrConfig.storage.smb || defaultSmbConfig()),
                password: '',
                hasPassword: !!(nvrConfig.storage.smb && nvrConfig.storage.smb.password)
            }
        },
        gdrive: {
            enabled: !!g.enabled,
            connected: !!g.refreshToken,
            clientId: g.clientId || '',
            hasClientSecret: !!g.clientSecret,
            hasRefreshToken: !!g.refreshToken,
            rootFolderName: g.rootFolderName || 'TBV_NVR',
            cameraIds: Array.isArray(g.cameraIds) ? g.cameraIds : [],
            maxGb: g.maxGb ?? 2000,
            minFreeMb: g.minFreeMb ?? 2000,
            concurrency: g.concurrency ?? 4,
            speedLimitMbps: g.speedLimitMbps ?? 0
        },
        notify: {
            telegramEnabled: !!n.telegramEnabled,
            hasCustomBotToken: !!n.botToken,
            hasEnvBotToken: !!String(process.env.TELEGRAM_BOT_TOKEN || '').trim(),
            chatId: n.chatId || '',
            alertOffline: n.alertOffline !== false,
            offlineDelaySec: n.offlineDelaySec ?? 60,
            alertDisk: n.alertDisk !== false,
            diskWarnPct: n.diskWarnPct ?? 85,
            diskCritPct: n.diskCritPct ?? 95
        },
        ai: (() => {
            const a = nvrConfig.ai || {};
            return {
                enabled: !!a.enabled,
                cameraIds: Array.isArray(a.cameraIds) ? a.cameraIds : [],
                detectPerson: a.detectPerson !== false,
                detectBike: a.detectBike !== false,
                detectCar: a.detectCar !== false,
                detectPet: !!a.detectPet,
                confidence: Math.max(20, Math.min(95, Number(a.confidence ?? 50))),
                cooldownSec: Math.max(5, Math.min(600, Number(a.cooldownSec ?? 45))),
                intervalSec: Math.max(0.5, Math.min(10, Number(a.intervalSec ?? 1.5))),
                motionSensitivity: ['low', 'medium', 'high'].includes(a.motionSensitivity) ? a.motionSensitivity : 'medium',
                telegramPhoto: a.telegramPhoto !== false,
                scheduleMode: a.scheduleMode === 'window' ? 'window' : 'always',
                scheduleStart: a.scheduleStart || '22:00',
                scheduleEnd: a.scheduleEnd || '06:00',
                maxEvents: Math.max(20, Math.min(500, Number(a.maxEvents ?? 200))),
                zoneEnabled: !!a.zoneEnabled,
                zones: (a.zones && typeof a.zones === 'object') ? a.zones : {},
                faceEnabled: !!a.faceEnabled,
                faceAlertStrangerOnly: !!a.faceAlertStrangerOnly,
                faceThreshold: Math.max(20, Math.min(85, Number(a.faceThreshold ?? 38))),
                loiteringEnabled: !!a.loiteringEnabled,
                loiteringSec: Math.max(5, Math.min(600, Number(a.loiteringSec ?? 30)))
            };
        })()
    };
}

// =============================================================================
// 9B. ĐỘNG CƠ GHÉP & XUẤT VIDEO NHIỀU PHÚT (FFMPEG CONCAT -C COPY / H.264)
// =============================================================================
const exportJobs = new Map(); // jobId -> { id, status, progressPct, progressText, totalClips, readyClips, filePath, fileName, size, error, createdAt, updatedAt }

function cleanupOldExports() {
    const now = Date.now();
    const maxAgeMs = 30 * 60 * 1000;
    for (const [jid, job] of exportJobs.entries()) {
        if (job.status !== 'running' && (now - (job.updatedAt || job.createdAt || 0)) > maxAgeMs) {
            try { if (job.filePath && fs.existsSync(job.filePath)) fs.unlinkSync(job.filePath); } catch (_) {}
            exportJobs.delete(jid);
        }
    }
    const dirs = [RAM_EXPORT_DIR, EXPORT_DISK_DIR];
    if (isExternalMountAvailable()) dirs.push(path.join(nvrConfig.storage.localPath, '.tbv_tmp', 'exports'));
    for (const d of dirs) {
        try {
            if (!fs.existsSync(d)) continue;
            for (const f of fs.readdirSync(d)) {
                const full = path.join(d, f);
                try {
                    const st = fs.statSync(full);
                    if (st.isFile() && (now - st.mtimeMs) > maxAgeMs) fs.unlinkSync(full);
                } catch (_) {}
            }
        } catch (_) {}
    }
    prunePlayCache(RAM_EXPORT_DIR, 350 * 1048576);
    if (isExternalMountAvailable()) {
        prunePlayCache(path.join(nvrConfig.storage.localPath, '.tbv_tmp', 'exports'), 2048 * 1048576);
    }
}

async function collectPlaybackSegmentsForDay(cam, dateStr, source = 'auto', forceDriveScan = false) {
    const camKey = normalizeCamKey(cam.name);
    const segMap = new Map();

    // 1A. Quét ổ cứng mount trực tiếp (nếu có)
    if (source === 'auto' || source === 'local') {
        const dateDir = path.join(nvrConfig.storage.localPath || DEFAULT_LOCAL_REC_DIR, dateStr);
        if (isLocalMountMode() && fs.existsSync(dateDir)) {
            for (const sub of fs.readdirSync(dateDir)) {
                if (normalizeCamKey(sub) !== camKey && sub !== cam.id) continue;
                const localDir = path.join(dateDir, sub);
                try { if (!fs.statSync(localDir).isDirectory()) continue; } catch (_) { continue; }
                for (const fn of fs.readdirSync(localDir).filter(f => f.endsWith('.mp4')).sort()) {
                    try {
                        const st = fs.statSync(path.join(localDir, fn));
                        const pt = parseClipTime(fn);
                        const segKey = pt.timeLabel || fn;
                        segMap.set(segKey, {
                            fileName: fn,
                            localFolder: sub,
                            timeLabel: pt.timeLabel,
                            startSec: pt.startSec,
                            size: st.size,
                            hasLocal: true,
                            hasSmb: false,
                            smbRelPath: '',
                            hasDrive: false,
                            driveFileId: ''
                        });
                    } catch (_) {}
                }
            }
        }

        // 1B. Quét chỉ mục NAS SMB
        if (isSmbMode()) {
            const matchSmbEntry = (sf) => {
                if (sf.dateStr !== dateStr) return false;
                if (sf.camId === cam.id) return true;
                return normalizeCamKey(sf.camName || sf.camSlug) === camKey;
            };
            let matchedSmb = smbIndex.files.filter(matchSmbEntry);
            if (forceDriveScan || matchedSmb.length === 0) {
                await syncSmbDayForCamera(cam, dateStr, forceDriveScan);
                matchedSmb = smbIndex.files.filter(matchSmbEntry);
            }
            for (const sf of matchedSmb) {
                const pt = parseClipTime(sf.fileName);
                const segKey = pt.timeLabel || sf.fileName;
                const existing = segMap.get(segKey);
                if (existing) {
                    existing.hasSmb = true;
                    existing.smbRelPath = sf.relPath;
                } else {
                    segMap.set(segKey, {
                        fileName: sf.fileName,
                        localFolder: '',
                        timeLabel: pt.timeLabel,
                        startSec: pt.startSec,
                        size: sf.size || 0,
                        hasLocal: false,
                        hasSmb: true,
                        smbRelPath: sf.relPath,
                        hasDrive: false,
                        driveFileId: ''
                    });
                }
            }
        }
    }

    // 2. Quét chỉ mục Google Drive
    if (source === 'auto' || source === 'drive') {
        const matchDriveEntry = (df) => {
            if (df.dateStr !== dateStr) return false;
            if (df.camId === cam.id) return true;
            return normalizeCamKey(df.camName || df.camSlug) === camKey;
        };
        let matchedDrive = driveIndex.files.filter(matchDriveEntry);
        if (nvrConfig.gdrive.refreshToken && (forceDriveScan || matchedDrive.length === 0)) {
            await syncDriveDayForCamera(cam, dateStr, forceDriveScan);
            matchedDrive = driveIndex.files.filter(matchDriveEntry);
        }
        for (const df of matchedDrive) {
            const pt = parseClipTime(df.fileName);
            const segKey = pt.timeLabel || df.fileName;
            const existing = segMap.get(segKey);
            if (existing) {
                existing.hasDrive = true;
                existing.driveFileId = df.fileId;
            } else {
                segMap.set(segKey, {
                    fileName: df.fileName,
                    localFolder: '',
                    timeLabel: pt.timeLabel,
                    startSec: pt.startSec,
                    size: df.size || 0,
                    hasLocal: false,
                    hasSmb: false,
                    smbRelPath: '',
                    hasDrive: true,
                    driveFileId: df.fileId
                });
            }
        }
    }

    return Array.from(segMap.values()).sort((a, b) => a.startSec - b.startSec);
}

function fmtSecHHMM(sec) {
    const s = Math.max(0, Math.min(86399, Math.floor(sec || 0)));
    const hh = String(Math.floor(s / 3600)).padStart(2, '0');
    const mm = String(Math.floor((s % 3600) / 60)).padStart(2, '0');
    return `${hh}-${mm}`;
}

async function resolveSegmentLocalPath(cam, dateStr, seg, source) {
    const baseDateDir = path.join(nvrConfig.storage.localPath || DEFAULT_LOCAL_REC_DIR, dateStr);
    if (source !== 'drive' && seg.hasLocal && seg.localFolder) {
        const direct = path.join(baseDateDir, seg.localFolder, seg.fileName);
        if (fs.existsSync(direct) && fs.statSync(direct).size > 1024) return direct;
    }
    if (source !== 'drive' && isLocalMountMode() && fs.existsSync(baseDateDir)) {
        const cands = [
            path.join(baseDateDir, sanitizeFolderName(cam.name, cam.id), seg.fileName),
            path.join(baseDateDir, sanitizeSlug(cam.name, cam.id), seg.fileName)
        ];
        const hit = cands.find(x => fs.existsSync(x) && fs.statSync(x).size > 1024);
        if (hit) return hit;
    }
    if (source !== 'drive' && seg.smbRelPath && isSmbMode()) {
        try { return await downloadSmbFileToCache(seg.smbRelPath); } catch (_) {}
    }
    if (seg.driveFileId) {
        return await downloadDriveFileToCache(seg.driveFileId);
    }
    return '';
}

async function runMultiClipExportJob(job, cam, dateStr, source, selectedSegs, compatH264) {
    const expDir = getExportDir();
    const listFile = path.join(expDir, `concat_${job.id}.txt`);
    const outFile = path.join(expDir, `${job.id}.mp4`);
    try {
        const localPaths = [];
        for (let i = 0; i < selectedSegs.length; i++) {
            const seg = selectedSegs[i];
            job.readyClips = i;
            job.progressPct = Math.min(72, Math.round(((i + 0.2) / selectedSegs.length) * 72));
            job.progressText = seg.hasLocal
                ? `Đang chuẩn bị đoạn ${i + 1}/${selectedSegs.length} (${seg.timeLabel}) từ ổ cứng...`
                : `Đang tải đoạn ${i + 1}/${selectedSegs.length} (${seg.timeLabel}) từ ${seg.hasSmb ? 'SMB' : 'Google Drive'}...`;
            job.updatedAt = Date.now();
            const fp = await resolveSegmentLocalPath(cam, dateStr, seg, source);
            if (fp && fs.existsSync(fp) && fs.statSync(fp).size > 1024) {
                localPaths.push(fp);
            }
        }
        job.readyClips = localPaths.length;
        if (!localPaths.length) {
            throw new Error('Không lấy được file video nào trong khoảng thời gian đã chọn!');
        }

        const listBody = localPaths.map(p => `file '${String(p).replace(/'/g, "'\\''")}'`).join('\n') + '\n';
        fs.writeFileSync(listFile, listBody, { encoding: 'utf8', mode: 0o600 });

        if (job.cancelled) throw new Error('Đã hủy tác vụ ghép video.');

        const probe = await probeVideoFile(localPaths[0]);
        const isHevc = (probe && probe.codec === 'hevc');
        const alreadyH264 = (probe && probe.codec === 'h264');
        const needTranscode = !!(compatH264 && !alreadyH264);

        const segSec = Math.max(30, Math.min(600, parseInt(nvrConfig.storage.segmentSeconds || 60, 10)));
        const totalEstSec = Math.max(10, localPaths.length * segSec);
        const fmtMmSs = (sec) => {
            const s = Math.max(0, Math.floor(sec || 0));
            return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;
        };

        const useGpuTranscode = !!(needTranscode && isVaapiAvailable());
        job.progressPct = 76;
        job.progressText = needTranscode
            ? `Đang chuyển mã H.264 ${useGpuTranscode ? '(GPU Intel VAAPI ⚡)' : '(CPU)'} (${localPaths.length} đoạn ~${fmtMmSs(totalEstSec)})...`
            : (compatH264 && alreadyH264
                ? `Video gốc đã là chuẩn H.264 — đang ghép siêu tốc ${localPaths.length} đoạn...`
                : `Đang ghép nối nhanh ${localPaths.length} đoạn video (không chuyển mã)...`);
        job.updatedAt = Date.now();

        const runExportFfmpeg = (useVaapiForThisRun) => {
            const ffArgs = ['-y', '-hide_banner', '-loglevel', 'error', '-progress', 'pipe:1', '-nostats'];
            if (needTranscode && useVaapiForThisRun) {
                ffArgs.push(
                    '-vaapi_device', VAAPI_DEVICE,
                    '-hwaccel', 'vaapi', '-hwaccel_output_format', 'vaapi',
                    '-f', 'concat', '-safe', '0', '-i', listFile,
                    '-vf', 'format=nv12|vaapi,hwupload',
                    '-c:v', 'h264_vaapi', '-rc_mode', 'CQP', '-qp', '20',
                    '-c:a', 'aac', '-ar', '16000', '-ac', '1', '-b:a', '48k',
                    '-movflags', '+faststart',
                    outFile
                );
            } else if (needTranscode) {
                ffArgs.push(
                    '-f', 'concat', '-safe', '0', '-i', listFile,
                    '-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '24', '-pix_fmt', 'yuv420p', '-threads', '2',
                    '-c:a', 'aac', '-ar', '16000', '-ac', '1', '-b:a', '48k',
                    '-movflags', '+faststart',
                    outFile
                );
            } else {
                ffArgs.push('-f', 'concat', '-safe', '0', '-i', listFile, '-c', 'copy');
                if (isHevc) ffArgs.push('-tag:v', 'hvc1');
                ffArgs.push('-movflags', '+faststart', outFile);
            }

            return new Promise((resolve, reject) => {
                const p = spawn('ffmpeg', ffArgs, { stdio: ['ignore', 'pipe', 'pipe'] });
                job.proc = p;
                let errBuf = '';
                let outBuf = '';
                let curSpeed = '';
                const timer = setTimeout(() => {
                    try { p.kill('SIGKILL'); } catch (_) {}
                    reject(new Error('Quá thời gian ghép video (timeout)! Hãy giảm độ dài khoảng thời gian.'));
                }, needTranscode ? 12 * 60 * 1000 : 180 * 1000);

                p.stdout.on('data', chunk => {
                    outBuf += chunk.toString('utf8');
                    const lines = outBuf.split(/\r?\n/);
                    outBuf = lines.pop() || '';
                    for (const ln of lines) {
                        if (ln.startsWith('speed=')) {
                            const sp = ln.slice(6).trim();
                            if (sp && sp !== 'N/A') curSpeed = sp;
                        } else if (ln.startsWith('out_time_us=') || ln.startsWith('out_time_ms=')) {
                            const rawVal = Number(ln.split('=')[1] || 0);
                            if (Number.isFinite(rawVal) && rawVal > 0) {
                                const doneSec = rawVal / 1000000;
                                const ratio = Math.max(0, Math.min(1, doneSec / totalEstSec));
                                job.progressPct = Math.min(99, 76 + Math.round(ratio * 23));
                                job.updatedAt = Date.now();
                                if (needTranscode) {
                                    const tag = useVaapiForThisRun ? 'GPU VAAPI ⚡' : 'CPU';
                                    job.progressText = `Đang chuyển mã H.264 (${tag}): ${fmtMmSs(doneSec)} / ${fmtMmSs(totalEstSec)}${curSpeed ? ` (${curSpeed})` : ''}...`;
                                } else {
                                    job.progressText = `Đang ghép nối: ${fmtMmSs(doneSec)} / ${fmtMmSs(totalEstSec)}...`;
                                }
                            }
                        }
                    }
                });

                p.stderr.on('data', d => { errBuf += d.toString('utf8'); });
                p.on('error', e => { job.proc = null; clearTimeout(timer); reject(e); });
                p.on('exit', code => {
                    job.proc = null;
                    clearTimeout(timer);
                    if (job.cancelled) return reject(new Error('Đã hủy tác vụ ghép video.'));
                    if (code === 0 && fs.existsSync(outFile) && fs.statSync(outFile).size > 1024) {
                        resolve();
                    } else {
                        reject(new Error('FFmpeg ghép video thất bại: ' + (errBuf.trim().slice(-180) || `code ${code}`)));
                    }
                });
            });
        };

        if (useGpuTranscode) {
            try {
                await runExportFfmpeg(true);
            } catch (gpuErr) {
                if (job.cancelled) throw gpuErr;
                try { if (fs.existsSync(outFile)) fs.unlinkSync(outFile); } catch (_) {}
                job.progressText = 'GPU VAAPI không khớp luồng này — đang tự chuyển sang CPU libx264...';
                job.updatedAt = Date.now();
                await runExportFfmpeg(false);
            }
        } else {
            await runExportFfmpeg(false);
        }

        const st = fs.statSync(outFile);
        job.status = 'done';
        job.progressPct = 100;
        job.filePath = outFile;
        job.size = st.size;
        job.progressText = `✅ Đã ghép xong ${localPaths.length} đoạn (${(st.size / 1048576).toFixed(1)} MB) — Sẵn sàng tải về!`;
        job.updatedAt = Date.now();
    } catch (e) {
        try { if (fs.existsSync(outFile)) fs.unlinkSync(outFile); } catch (_) {}
        job.status = 'error';
        job.error = (e && e.message) ? e.message : 'Lỗi ghép video';
        job.progressText = '❌ ' + job.error;
        job.updatedAt = Date.now();
    } finally {
        try { if (fs.existsSync(listFile)) fs.unlinkSync(listFile); } catch (_) {}
    }
}

// =============================================================================
// 9C. ĐỘNG CƠ AI NHẬN DIỆN NGƯỜI / XE LỌC 2 TẦNG (YOLOv8n ONNX + TELEGRAM ẢNH)
// =============================================================================
let aiEvents = [];
function loadAiEvents() {
    try {
        if (!fs.existsSync(AI_EVENTS_DIR)) fs.mkdirSync(AI_EVENTS_DIR, { recursive: true, mode: 0o700 });
        if (fs.existsSync(AI_EVENTS_FILE)) {
            const arr = JSON.parse(fs.readFileSync(AI_EVENTS_FILE, 'utf8'));
            if (Array.isArray(arr)) {
                let repaired = false;
                for (const e of arr) {
                    if (e && e.ts && (!e.timeLabel || String(e.timeLabel).includes('undefined') || !Number.isFinite(e.startSec))) {
                        const vn = getVnNowParts(Number(e.ts));
                        e.dateStr = vn.dateIso;
                        e.timeLabel = vn.timeStr;
                        e.startSec = vn.hour * 3600 + vn.min * 60 + vn.sec;
                        repaired = true;
                    }
                }
                aiEvents = arr;
                if (repaired) saveAiEvents();
            }
        }
    } catch (_) { aiEvents = []; }
}
function saveAiEvents() {
    try { writeJsonAtomic(AI_EVENTS_FILE, aiEvents, false, 0o600); } catch (_) {}
}
loadAiEvents();

let aiFaces = [];
function loadAiFaces() {
    try {
        if (!fs.existsSync(AI_FACES_DIR)) fs.mkdirSync(AI_FACES_DIR, { recursive: true, mode: 0o700 });
        if (fs.existsSync(AI_FACES_FILE)) {
            const arr = JSON.parse(fs.readFileSync(AI_FACES_FILE, 'utf8'));
            if (Array.isArray(arr)) aiFaces = arr;
        }
    } catch (_) { aiFaces = []; }
}
function saveAiFaces() {
    try { writeJsonAtomic(AI_FACES_FILE, aiFaces, false, 0o600); } catch (_) {}
}
loadAiFaces();

const aiRuntime = {
    faceReady: false,
    faceErr: '',
    faceCount: aiFaces.length,
    proc: null,
    ready: false,
    starting: false,
    lastErr: '',
    lastInferMs: 0,
    scansTotal: 0,
    skippedTotal: 0,
    reqSeq: 0,
    pending: new Map(),
    loopTimer: null,
    camCursor: 0,
    lastAlertByCam: new Map(),
    busy: false
};

function isAiEnvironmentReady() {
    return fs.existsSync(AI_PYTHON_BIN) && fs.existsSync(AI_MODEL_PATH) && fs.existsSync(AI_WORKER_SCRIPT);
}

function getAiEnabledGroups() {
    const a = nvrConfig.ai || {};
    const g = [];
    if (a.detectPerson !== false) g.push('person');
    if (a.detectBike !== false) g.push('bike');
    if (a.detectCar !== false) g.push('car');
    if (a.detectPet) g.push('pet');
    return g.length ? g : ['person'];
}

function getMotionMinRatio() {
    const s = (nvrConfig.ai && nvrConfig.ai.motionSensitivity) || 'medium';
    if (s === 'high') return 0.0018;
    if (s === 'low') return 0.010;
    return 0.004;
}

function isWithinAiSchedule() {
    const a = nvrConfig.ai || {};
    if (a.scheduleMode !== 'window') return true;
    const parseMin = (hhmm) => {
        const m = String(hhmm || '').match(/^(\d{1,2}):(\d{2})/);
        return m ? (parseInt(m[1], 10) * 60 + parseInt(m[2], 10)) : 0;
    };
    const startM = parseMin(a.scheduleStart || '22:00');
    const endM = parseMin(a.scheduleEnd || '06:00');
    const vn = getVnNowParts();
    const curM = vn.hour * 60 + vn.min;
    if (startM === endM) return true;
    if (startM < endM) return curM >= startM && curM < endM;
    return (curM >= startM) || (curM < endM);
}

function stopAiWorker() {
    if (aiRuntime.loopTimer) { clearTimeout(aiRuntime.loopTimer); aiRuntime.loopTimer = null; }
    for (const [, p] of aiRuntime.pending.entries()) {
        clearTimeout(p.timer);
        p.reject(new Error('AI Worker đã dừng'));
    }
    aiRuntime.pending.clear();
    if (aiRuntime.proc) {
        const old = aiRuntime.proc;
        aiRuntime.proc = null;
        try { old.stdin.write(JSON.stringify({ cmd: 'quit' }) + '\n'); } catch (_) {}
        setTimeout(() => { try { old.kill('SIGKILL'); } catch (_) {} }, 1200);
    }
    aiRuntime.ready = false;
    aiRuntime.starting = false;
}

function ensureAiWorkerStarted() {
    if (aiRuntime.proc && aiRuntime.ready) return Promise.resolve(true);
    if (!isAiEnvironmentReady()) {
        aiRuntime.lastErr = 'Thiếu môi trường Python AI, model yolov8n.onnx hoặc nvr_ai_worker.py';
        return Promise.resolve(false);
    }
    if (aiRuntime.starting) {
        return new Promise((resolve) => {
            const t = setInterval(() => {
                if (!aiRuntime.starting) { clearInterval(t); resolve(aiRuntime.ready); }
            }, 150);
            setTimeout(() => { clearInterval(t); resolve(aiRuntime.ready); }, 15000);
        });
    }

    aiRuntime.starting = true;
    aiRuntime.lastErr = '';
    return new Promise((resolve) => {
        const proc = spawn(AI_PYTHON_BIN, ['-u', AI_WORKER_SCRIPT], {
            stdio: ['pipe', 'pipe', 'pipe'],
            env: { ...process.env, TBV_AI_MODEL: AI_MODEL_PATH, TBV_FACES_DB: AI_FACES_FILE, TBV_AI_THREADS: '2' }
        });
        aiRuntime.proc = proc;
        let outBuf = '';
        let resolvedStart = false;
        const finishStart = (ok) => {
            if (resolvedStart) return;
            resolvedStart = true;
            aiRuntime.starting = false;
            aiRuntime.ready = ok;
            resolve(ok);
        };
        const startTimer = setTimeout(() => {
            aiRuntime.lastErr = 'Khởi động AI Worker quá hạn (timeout)';
            finishStart(false);
        }, 20000);

        proc.stdout.on('data', (chunk) => {
            outBuf += chunk.toString('utf8');
            const lines = outBuf.split(/\r?\n/);
            outBuf = lines.pop() || '';
            for (const line of lines) {
                if (!line.trim()) continue;
                let msg = null;
                try { msg = JSON.parse(line); } catch (_) { continue; }
                if (typeof msg.ready === 'boolean') {
                    clearTimeout(startTimer);
                    if (!msg.ready) aiRuntime.lastErr = msg.error || 'Lỗi nạp model AI';
                    if (typeof msg.faceReady === 'boolean') aiRuntime.faceReady = msg.faceReady;
                    if (msg.faceErr !== undefined) aiRuntime.faceErr = String(msg.faceErr || '');
                    if (msg.faceCount !== undefined) aiRuntime.faceCount = Number(msg.faceCount || 0);
                    finishStart(msg.ready);
                    continue;
                }
                if (msg.reqId !== undefined && aiRuntime.pending.has(msg.reqId)) {
                    const p = aiRuntime.pending.get(msg.reqId);
                    aiRuntime.pending.delete(msg.reqId);
                    clearTimeout(p.timer);
                    p.resolve(msg);
                }
            }
        });

        proc.stderr.on('data', (chunk) => {
            const txt = chunk.toString('utf8').trim();
            if (txt) aiRuntime.lastErr = txt.slice(-220);
        });

        proc.on('error', (err) => {
            clearTimeout(startTimer);
            aiRuntime.lastErr = err.message;
            if (aiRuntime.proc === proc) aiRuntime.proc = null;
            finishStart(false);
        });

        proc.on('exit', (code) => {
            clearTimeout(startTimer);
            if (aiRuntime.proc === proc) {
                aiRuntime.proc = null;
                aiRuntime.ready = false;
            }
            for (const [, p] of aiRuntime.pending.entries()) {
                clearTimeout(p.timer);
                p.reject(new Error(`AI Worker đã thoát (code ${code})`));
            }
            aiRuntime.pending.clear();
            finishStart(false);
        });
    });
}

async function callAiWorkerCmd(cmd, payload = {}, timeoutMs = 12000) {
    const ok = await ensureAiWorkerStarted();
    if (!ok || !aiRuntime.proc) {
        return { ok: false, error: aiRuntime.lastErr || 'AI Worker chưa sẵn sàng' };
    }
    const reqId = ++aiRuntime.reqSeq;
    return new Promise((resolve) => {
        const timer = setTimeout(() => {
            aiRuntime.pending.delete(reqId);
            resolve({ ok: false, error: 'Quá thời gian phản hồi từ AI Worker' });
        }, timeoutMs);
        aiRuntime.pending.set(reqId, {
            resolve,
            reject: (err) => resolve({ ok: false, error: err.message }),
            timer
        });
        try {
            aiRuntime.proc.stdin.write(JSON.stringify({ cmd, reqId, ...payload }) + '\n');
        } catch (e) {
            clearTimeout(timer);
            aiRuntime.pending.delete(reqId);
            resolve({ ok: false, error: e.message });
        }
    });
}

async function callAiWorkerScan(payload) {
    return callAiWorkerCmd('scan', payload, 12000);
}

function pruneAiEventsDisk() {
    const maxKeep = Math.max(20, Math.min(500, Number((nvrConfig.ai && nvrConfig.ai.maxEvents) || 200)));
    while (aiEvents.length > maxKeep) {
        const old = aiEvents.pop();
        if (old && old.imagePath) {
            try { if (fs.existsSync(old.imagePath)) fs.unlinkSync(old.imagePath); } catch (_) {}
        }
    }
}

function recordAiEvent(cam, dets, imgPath, inferMs, isTest = false) {
    const vn = getVnNowParts();
    const secOfDay = vn.hour * 3600 + vn.min * 60 + vn.sec;
    const summaryMap = {};
    for (const d of dets) summaryMap[d.label] = (summaryMap[d.label] || 0) + 1;
    const labels = Object.keys(summaryMap);
    const summaryText = Object.entries(summaryMap).map(([k, v]) => (v > 1 ? `${v} ${k}` : k)).join(', ');

    const evt = {
        id: `ai_${Date.now()}_${crypto.randomBytes(3).toString('hex')}`,
        ts: Date.now(),
        dateStr: vn.dateIso,
        timeLabel: `${String(vn.hour).padStart(2, '0')}:${String(vn.min).padStart(2, '0')}:${String(vn.sec).padStart(2, '0')}`,
        startSec: secOfDay,
        camId: cam.id,
        camName: cam.name,
        labels,
        summary: summaryText || (isTest ? 'Không có đối tượng' : 'Phát hiện'),
        topScore: dets.length ? Math.round(dets[0].score * 100) : 0,
        inferMs: Math.round(inferMs || 0),
        imagePath: imgPath || '',
        isTest: !!isTest
    };
    if (!isTest) {
        aiEvents.unshift(evt);
        try { require('./tbv_ledger_2tier').updateNvrAiLedger(NVR_DATA_DIR, evt); } catch (e) {}
        pruneAiEventsDisk();
        saveAiEvents();
    }
    return evt;
}

function getAiTargetCameras() {
    const a = nvrConfig.ai || {};
    const ids = Array.isArray(a.cameraIds) ? a.cameraIds : [];
    const activeCams = nvrConfig.cameras.filter(c => c.enabled !== false);
    if (!ids.length) return [];
    return activeCams.filter(c => ids.includes(c.id));
}

async function runSingleAiLoopTick() {
    const a = nvrConfig.ai || {};
    if (!a.enabled) return;
    const cams = getAiTargetCameras();
    if (!cams.length) return;
    if (!isWithinAiSchedule()) return;
    if (aiRuntime.busy) return;

    aiRuntime.busy = true;
    try {
        const cam = cams[aiRuntime.camCursor % cams.length];
        aiRuntime.camCursor = (aiRuntime.camCursor + 1) % cams.length;
        const vn = getVnNowParts();
        const evtFileName = `evt_${cam.id}_${Date.now()}.jpg`;
        const savePath = path.join(AI_EVENTS_DIR, vn.dateIso, evtFileName);
        const frameUrls = [
            `http://${GO2RTC_HOST}:${GO2RTC_API_PORT}/api/frame.jpeg?src=${encodeURIComponent(cam.id + '_sub')}`,
            `http://${GO2RTC_HOST}:${GO2RTC_API_PORT}/api/frame.jpeg?src=${encodeURIComponent(cam.id + '_main')}`
        ];
        const stamp = `${sanitizeSlug(cam.name, cam.id)} | ${vn.dateIso} ${String(vn.hour).padStart(2, '0')}:${String(vn.min).padStart(2, '0')}:${String(vn.sec).padStart(2, '0')}`;
        const r = await callAiWorkerScan({
            camId: cam.id,
            frameUrls,
            groups: getAiEnabledGroups(),
            confidence: Math.max(0.2, Math.min(0.95, Number(a.confidence ?? 50) / 100)),
            motionMinRatio: getMotionMinRatio(),
            force: false,
            savePath,
            stamp,
            zoneEnabled: !!a.zoneEnabled,
            zonePoints: (a.zones && Array.isArray(a.zones[cam.id])) ? a.zones[cam.id] : null,
            faceEnabled: !!a.faceEnabled,
            faceAlertStrangerOnly: !!a.faceAlertStrangerOnly,
            faceThreshold: Math.max(0.20, Math.min(0.85, Number(a.faceThreshold ?? 38) / 100)),
            loiteringEnabled: !!a.loiteringEnabled,
            loiteringSec: Math.max(5, Math.min(600, Number(a.loiteringSec ?? 30)))
        });

        aiRuntime.scansTotal++;
        if (!r || !r.ok) {
            if (r && r.error) aiRuntime.lastErr = r.error;
            return;
        }
        aiRuntime.lastErr = '';
        if (r.skipped) {
            aiRuntime.skippedTotal++;
            return;
        }
        if (r.inferMs) aiRuntime.lastInferMs = Math.round(r.inferMs);

        const dets = Array.isArray(r.detections) ? r.detections : [];
        if (!dets.length) {
            try { if (fs.existsSync(savePath)) fs.unlinkSync(savePath); } catch (_) {}
            return;
        }

        const nowMs = Date.now();
        const cooldownMs = Math.max(5, Number(a.cooldownSec ?? 45)) * 1000;
        const lastTs = aiRuntime.lastAlertByCam.get(cam.id) || 0;
        if (nowMs - lastTs < cooldownMs) {
            try { if (fs.existsSync(savePath)) fs.unlinkSync(savePath); } catch (_) {}
            return;
        }
        aiRuntime.lastAlertByCam.set(cam.id, nowMs);

        const evt = recordAiEvent(cam, dets, r.saved ? savePath : '', r.inferMs, false);
        addAudit('ai', `AI phát hiện ${evt.summary} tại ${cam.name} (${evt.topScore}%)`);

        if (a.telegramPhoto !== false && nvrConfig.notify && nvrConfig.notify.telegramEnabled) {
            const caption = `🚨 [TBV NVR AI] Phát hiện ${evt.summary}\n📷 Camera: ${cam.name}${cam.location ? ` (${cam.location})` : ''}\n🕒 Thời gian: ${vn.fullStr}\n🎯 Độ tin cậy: ${evt.topScore}% · AI: ${evt.inferMs}ms`;
            if (evt.imagePath && fs.existsSync(evt.imagePath)) {
                sendTelegramPhoto(evt.imagePath, caption).catch(() => {});
            } else {
                sendTelegramAlert(caption).catch(() => {});
            }
        }
    } finally {
        aiRuntime.busy = false;
    }
}

function reconcileAiWorker() {
    if (aiRuntime.loopTimer) { clearTimeout(aiRuntime.loopTimer); aiRuntime.loopTimer = null; }
    const a = nvrConfig.ai || {};
    const cams = getAiTargetCameras();
    if (!a.enabled || !cams.length) {
        stopAiWorker();
        return;
    }
    ensureAiWorkerStarted();
    const tick = async () => {
        if (!nvrConfig.ai || !nvrConfig.ai.enabled) return;
        await runSingleAiLoopTick().catch(() => {});
        const baseMs = Math.max(500, Math.min(10000, Math.round(Number(nvrConfig.ai.intervalSec ?? 1.5) * 1000)));
        const activeCnt = Math.max(1, getAiTargetCameras().length);
        const stepMs = Math.max(350, Math.round(baseMs / activeCnt));
        if (nvrConfig.ai && nvrConfig.ai.enabled) {
            aiRuntime.loopTimer = setTimeout(tick, stepMs);
        }
    };
    aiRuntime.loopTimer = setTimeout(tick, 1500);
}

const server = http.createServer(async (req, res) => {
    const u = new URL(req.url, `http://127.0.0.1:${NVR_PORT}`);
    let p = u.pathname || '/';
    if (p === '/api/nvr') p = '/';
    else if (p.startsWith('/api/nvr/')) p = p.slice('/api/nvr'.length);
    if (req.method === 'GET' && (p === '/' || p === '/index.html' || p === '/nvr.html')) {
        try {
            const html = fs.readFileSync(path.join(__dirname, 'nvr.html'));
            res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-cache' });
            return res.end(html);
        } catch (e) {
            return sendJson(res, { success: false, message: 'Missing nvr.html' }, 500);
        }
    }
    if (req.method === 'GET' && p === '/icon.png') {
        try {
            const img = fs.readFileSync(path.join(__dirname, 'icon.png'));
            res.writeHead(200, { 'Content-Type': 'image/png', 'Cache-Control': 'public, max-age=86400' });
            return res.end(img);
        } catch (_) {
            res.writeHead(404); return res.end();
        }
    }
    if (p === '/auth-cookie') {
        return sendJson(res, { success: true, role: 'admin', standalone: true });
    }
    if (p === '/api/nvr-shares' || p === '/nvr-shares') {
        return sendJson(res, { success: true, shares: [], standalone: true });
    }
    const clientIp = req.headers['x-forwarded-for'] || req.socket.remoteAddress || '';

    try {
        // 1A-STOP. Dừng ngay tiến trình Live HLS của các camera không còn hiển thị -> hạ CPU tức thì
        if (p === '/live-hls/stop' && req.method === 'POST') {
            const b = await readBodyJson(req);
            const keepSet = new Set(Array.isArray(b.keepCamIds) ? b.keepCamIds.map(String) : []);
            let stopped = 0;
            for (const cid of Object.keys(liveHlsWorkers)) {
                if (!keepSet.has(cid)) {
                    stopLiveHls(cid);
                    stopped++;
                }
            }
            return sendJson(res, { success: true, stopped });
        }

        // 1A. Luồng Live HLS 1 giây (Tự động chuyển H.265 -> H.264 576p, H.264 giữ nguyên nhẹ CPU)
        if (p.startsWith('/live-hls/') && req.method === 'GET') {
            const parts = p.slice('/live-hls/'.length).split('/');
            const camId = decodeURIComponent(parts[0] || '').replace(/[^a-zA-Z0-9_-]/g, '');
            const fileName = path.basename(parts[1] || 'live.m3u8');
            const forceH264 = u.searchParams.get('h264') === '1';
            const cam = nvrConfig.cameras.find(c => c.id === camId && c.enabled !== false);
            if (!cam) return sendJson(res, { success: false, message: 'Camera không tồn tại' }, 404);

            if (fileName === 'live.m3u8') {
                const worker = await ensureLiveHlsWorker(cam, forceH264);
                worker.lastAccess = Date.now();
                // Với luồng chuyển mã H.265->H.264: đợi sẵn tối thiểu 2 đoạn .ts (~2s) để phát mượt không nháy/chớp hình
                const minSegs = (worker.mode === 'transcode_h264') ? 2 : 1;
                const deadline = Date.now() + 12000;
                while (Date.now() < deadline) {
                    if (fs.existsSync(worker.m3u8Path)) {
                        const txt = fs.readFileSync(worker.m3u8Path, 'utf8');
                        const segMatches = txt.match(/seg_\d+\.ts/g) || [];
                        if (segMatches.length >= minSegs) {
                            const buf = Buffer.from(txt, 'utf8');
                            res.writeHead(200, {
                                'Content-Type': 'application/vnd.apple.mpegurl',
                                'Cache-Control': 'no-cache, no-store, must-revalidate',
                                'X-Accel-Buffering': 'no',
                                'Content-Length': buf.length
                            });
                            return res.end(buf);
                        }
                    }
                    if (!liveHlsWorkers[cam.id]) break;
                    await new Promise(r => setTimeout(r, 250));
                }
                return sendJson(res, { success: false, message: worker.lastErr || 'Đang khởi tạo luồng camera, thử lại sau 2 giây...' }, 503);
            }

            if (/^seg_\d+\.ts$/.test(fileName)) {
                const worker = liveHlsWorkers[cam.id];
                if (!worker) return sendJson(res, { success: false, message: 'Luồng Live đã dừng' }, 404);
                worker.lastAccess = Date.now();
                const segFile = path.join(worker.dir, fileName);
                if (!fs.existsSync(segFile)) return sendJson(res, { success: false, message: 'Đoạn video đã xoay vòng' }, 404);
                const st = fs.statSync(segFile);
                res.writeHead(200, {
                    'Content-Type': 'video/mp2t',
                    'Cache-Control': 'no-cache, no-store',
                    'X-Accel-Buffering': 'no',
                    'Content-Length': st.size
                });
                pipeFileSafe(res, fs.createReadStream(segFile));
                return;
            }
            return sendJson(res, { success: false, message: 'File HLS không hợp lệ' }, 404);
        }

        // 1B. Proxy trực tiếp sang go2rtc nội bộ (/stream/* -> http://127.0.0.1:1984/api/*)
        if (p.startsWith('/stream/')) {
            const rawSub = p.slice('/stream/'.length);
            const normSub = path.posix.normalize('/' + rawSub).slice(1);
            const allowGet = /^(frame\.jpeg|stream\.(mp4|m3u8|ts|mse)|hls\/[a-zA-Z0-9._\/-]+)$/.test(normSub);
            const allowPost = (normSub === 'webrtc');
            if (rawSub.includes('..') || rawSub.includes('\\') ||
                ((req.method === 'GET' || req.method === 'HEAD') ? !allowGet : !(req.method === 'POST' && allowPost))) {
                return sendJson(res, { success: false, message: 'Stream endpoint bị chặn' }, 403);
            }
            const allowedStreams = new Set();
            for (const c of (nvrConfig.cameras || [])) {
                if (c && c.id) {
                    allowedStreams.add(`${c.id}_main`);
                    allowedStreams.add(`${c.id}_sub`);
                    allowedStreams.add(`${c.id}_h264`);
                }
            }
            const srcParams = u.searchParams.getAll('src');
            if (srcParams.some(v => !allowedStreams.has(v))) {
                return sendJson(res, { success: false, message: 'Tên luồng src không hợp lệ' }, 403);
            }
            const subPath = '/api/' + normSub + u.search;
            const fwdHeaders = { ...req.headers, host: `${GO2RTC_HOST}:${GO2RTC_API_PORT}` };
            for (const h of ['connection', 'transfer-encoding', 'authorization', 'cookie', 'x-admin-token', 'x-auth-token']) delete fwdHeaders[h];
            const upReq = http.request({
                hostname: GO2RTC_HOST,
                port: GO2RTC_API_PORT,
                path: subPath,
                method: req.method,
                headers: fwdHeaders
            }, (upRes) => {
                const hdrs = { ...upRes.headers, 'X-Accel-Buffering': 'no', 'Cache-Control': 'no-cache, no-store' };
                res.writeHead(upRes.statusCode || 200, hdrs);
                upRes.pipe(res);
            });
            upReq.on('error', () => {
                if (!res.headersSent && !res.writableEnded) sendJson(res, { success: false, message: 'Dịch vụ go2rtc chưa chạy trên 127.0.0.1:1984' }, 502);
            });
            res.on('close', () => {
                if (!res.writableEnded) upReq.destroy();
            });
            if (req.method === 'GET' || req.method === 'HEAD') upReq.end();
            else req.pipe(upReq);
            return;
        }

        // 2. Tổng quan trạng thái hệ thống & cấu hình
        if (p === '/status' && req.method === 'GET') {
            const isAdminReq = process.env.NVR_STANDALONE_HA === '1' || req.headers['x-tbv-nvr-role'] === 'admin';
            if (u.searchParams.get('probe') === '1' && isLocalMountMode()) {
                await probeExternalDiskHealth(true);
            }
            const totalRam = os.totalmem();
            const freeRam = os.freemem();
            const usedRam = totalRam - freeRam;
            const extOffline = isLocalMountMode() && extDiskHealth.checked && !extDiskHealth.online;
            const localDisk = extOffline
                ? { ok: false, offline: true, path: nvrConfig.storage.localPath, totalBytes: 0, usedBytes: 0, freeBytes: 0, percent: 0 }
                : getDiskStatSync(isLocalMountMode() ? nvrConfig.storage.localPath : NVR_DATA_DIR);
            const shmDisk = fs.existsSync('/dev/shm') ? getDiskStatSync('/dev/shm') : null;
            const g2 = await go2rtcRequest('GET', '/api/streams');
            let driveQuota = gdriveQuotaCache.data;
            if (!driveQuota && nvrConfig.gdrive.refreshToken) {
                try { driveQuota = await fetchDriveAbout(false); } catch (_) {}
            }
            let smbQuota = smbQuotaCache.data;
            if (!smbQuota && isSmbMode()) {
                try { smbQuota = await fetchSmbQuota(null, false); } catch (_) {}
            }
            return sendJson(res, {
                success: true,
                now: getVnNowParts(),
                go2rtcOnline: g2.ok,
                system: {
                    cpuPercent: cachedCpuPct,
                    ramUsedGb: +(usedRam / 1073741824).toFixed(2),
                    ramTotalGb: +(totalRam / 1073741824).toFixed(2),
                    ramPercent: Math.round((usedRam / totalRam) * 100),
                    disk: isAdminReq ? localDisk : { ...localDisk, path: '' },
                    shm: shmDisk,
                    effectiveBufferMode: getEffectiveBufferMode(),
                    gpuVaapiActive: isVaapiAvailable(),
                    gpuPercent: isVaapiAvailable() ? cachedGpuPct : null,
                    gpuFreqMhz: cachedGpuFreqMhz,
                    externalDisk: {
                        monitored: isLocalMountMode(),
                        checked: extDiskHealth.checked,
                        online: isLocalMountMode() ? extDiskHealth.online : true,
                        path: isAdminReq ? (nvrConfig.storage.localPath || '') : '',
                        reason: extDiskHealth.reason || '',
                        lastCheckTs: extDiskHealth.lastCheckTs,
                        lastChangeTs: extDiskHealth.lastChangeTs,
                        offlineSinceTs: extDiskHealth.offlineSinceTs
                    }
                },
                aiStatus: (() => {
                    const today = getVnNowParts().dateIso;
                    const todayCnt = aiEvents.filter(e => e.dateStr === today).length;
                    const top = aiEvents.length ? aiEvents[0] : null;
                    const latestEvent = top ? {
                        id: top.id,
                        ts: top.ts,
                        dateStr: top.dateStr,
                        timeLabel: top.timeLabel,
                        startSec: top.startSec,
                        camId: top.camId,
                        camName: top.camName,
                        summary: top.summary,
                        topScore: top.topScore || 0,
                        imageUrl: (top.imagePath && fs.existsSync(top.imagePath)) ? `/api/nvr/ai/event-image?id=${encodeURIComponent(top.id)}` : ''
                    } : null;
                    return {
                        envReady: isAiEnvironmentReady(),
                        enabled: !!(nvrConfig.ai && nvrConfig.ai.enabled),
                        running: !!(aiRuntime.proc && aiRuntime.ready),
                        inSchedule: isWithinAiSchedule(),
                        activeCamCount: getAiTargetCameras().length,
                        lastInferMs: aiRuntime.lastInferMs,
                        scansTotal: aiRuntime.scansTotal,
                        skippedTotal: aiRuntime.skippedTotal,
                        todayCount: todayCnt,
                        totalEvents: aiEvents.length,
                        lastErr: aiRuntime.lastErr,
                        faceReady: !!aiRuntime.faceReady,
                        faceErr: aiRuntime.faceErr || '',
                        faceCount: aiFaces.length,
                        latestEvent
                    };
                })(),
                localQueue: (() => {
                    if (isLocalMountMode()) refreshLocalStatsCache(false).catch(() => {});
                    const writingCnt = nvrConfig.cameras.filter(c => camNeedsLocal(c) && camRuntime[c.id]?.status === 'recording').length;
                    return {
                        writing: writingCnt,
                        savedCount: localStats.savedCount || 0,
                        savedBytes: localStats.savedBytes || 0,
                        errorCount: localStats.errorCount || 0,
                        cleanedCount: localStats.cleanedCount || 0,
                        lastErr: localStats.lastErr || '',
                        recentLogs: localRecentLog.slice(0, 30),
                        disk: isAdminReq ? localDisk : { ...localDisk, path: '' }
                    };
                })(),
                smbQueue: {
                    waiting: smbQueue.length,
                    uploading: smbActiveUploads,
                    uploadedCount: smbIndex.stats.uploadedCount || 0,
                    uploadedBytes: smbIndex.stats.uploadedBytes || 0,
                    errorCount: smbIndex.stats.errorCount || 0,
                    cleanedCount: smbIndex.stats.cleanedCount || 0,
                    failedRetryCount: smbFailedItems.length,
                    lastErr: lastSmbErr,
                    quota: smbQuota,
                    syncState: smbSyncState,
                    recentLogs: getSmbRecentView()
                },
                driveQueue: {
                    waiting: driveQueue.length,
                    uploading: driveActiveUploads,
                    uploadedCount: driveIndex.stats.uploadedCount || 0,
                    uploadedBytes: driveIndex.stats.uploadedBytes || 0,
                    errorCount: driveIndex.stats.errorCount || 0,
                    cleanedCount: driveIndex.stats.cleanedCount || 0,
                    failedRetryCount: driveFailedItems.length,
                    lastErr: lastDriveErr,
                    quota: driveQuota,
                    syncState: driveSyncState,
                    recentLogs: getDriveRecentView()
                },
                config: (() => { const cfg = maskConfigForUi(isAdminReq); if (!isAdminReq) { cfg.storage = { mode: cfg.storage.mode, effectiveBufferMode: cfg.storage.effectiveBufferMode, localDays: cfg.storage.localDays, smb: { enabled: !!(cfg.storage.smb && cfg.storage.smb.enabled) } }; cfg.gdrive = { enabled: !!cfg.gdrive.enabled }; cfg.notify = { enabled: !!cfg.notify.enabled }; } return cfg; })()
            });
        }

        // 3. Quản lý Camera (Thêm / Sửa / Xóa / Quét LAN / Test RTSP)
        if (p === '/cameras/scan' && req.method === 'POST') {
            const body = await readBodyJson(req);
            const list = await scanNetworkForCameras(body.cidr || DEFAULT_SCAN_CIDR);
            return sendJson(res, { success: true, cameras: list });
        }

        if (p === '/cameras/test' && req.method === 'POST') {
            const body = await readBodyJson(req);
            if (!body.rtspUrl || !isValidRtspUrl(body.rtspUrl)) return sendJson(res, { success: false, message: 'URL camera phải bắt đầu bằng rtsp:// hoặc rtsps://' }, 400);
            const info = await probeRtspStream(body.rtspUrl.trim());
            return sendJson(res, { success: info.ok, ...info });
        }

        if (p === '/cameras' && req.method === 'POST') {
            const b = await readBodyJson(req);
            if (!b.name || !b.rtspMain) return sendJson(res, { success: false, message: 'Vui lòng nhập Tên camera và đường dẫn RTSP chính!' });
            if (!isValidRtspUrl(b.rtspMain) || (b.rtspSub && !isValidRtspUrl(b.rtspSub))) {
                return sendJson(res, { success: false, message: 'URL camera phải bắt đầu bằng rtsp:// hoặc rtsps://' }, 400);
            }
            const isEdit = !!b.id && nvrConfig.cameras.some(c => c.id === b.id);
            const camObj = {
                id: isEdit ? b.id : ('cam_' + crypto.randomBytes(4).toString('hex')),
                name: String(b.name).trim(),
                location: String(b.location || 'Tầng 1').trim(),
                rtspMain: String(b.rtspMain).trim(),
                rtspSub: String(b.rtspSub || '').trim(),
                enabled: b.enabled !== false,
                recordMode: b.recordMode === 'off' ? 'off' : 'continuous',
                saveLocal: !!b.saveLocal,
                saveDrive: b.saveDrive !== false,
                audioEnabled: b.audioEnabled !== false
            };
            if (isEdit) {
                const idx = nvrConfig.cameras.findIndex(c => c.id === camObj.id);
                nvrConfig.cameras[idx] = camObj;
                stopCameraRecorder(camObj.id);
                stopLiveHls(camObj.id);
                delete camCodecCache[camObj.id];
                addAudit('camera', `Cập nhật camera "${camObj.name}"`, clientIp);
            } else {
                nvrConfig.cameras.push(camObj);
                addAudit('camera', `Thêm mới camera "${camObj.name}"`, clientIp);
            }
            saveConfig();
            await syncCameraToGo2rtc(camObj);
            reconcileAllRecorders();
            return sendJson(res, { success: true, camera: camObj, message: isEdit ? '✅ Đã cập nhật camera!' : '✅ Đã thêm camera mới!' });
        }

        if (p.startsWith('/cameras/') && req.method === 'DELETE') {
            const camId = decodeURIComponent(p.slice('/cameras/'.length));
            const target = nvrConfig.cameras.find(c => c.id === camId);
            if (!target) return sendJson(res, { success: false, message: 'Không tìm thấy camera!' }, 404);
            stopCameraRecorder(camId);
            nvrConfig.cameras = nvrConfig.cameras.filter(c => c.id !== camId);
            saveConfig();
            await removeCameraFromGo2rtc(camId);
            addAudit('camera', `Xóa camera "${target.name}"`, clientIp);
            return sendJson(res, { success: true, message: `🗑️ Đã xóa camera "${target.name}"!` });
        }

        // 4. Cài đặt Lưu trữ Ổ cứng / NAS
        if (p === '/storage' && req.method === 'POST') {
            const b = await readBodyJson(req);
            const prevSmb = (nvrConfig.storage && nvrConfig.storage.smb) || defaultSmbConfig();
            const mode = ['off', 'smb', 'local'].includes(b.mode) ? b.mode : (b.localEnabled ? 'local' : 'off');
            const bufferMode = ['ram', 'external', 'os_disk'].includes(b.bufferMode) ? b.bufferMode : 'os_disk';
            const inSmb = b.smb || {};
            const nextSmb = {
                host: String(inSmb.host !== undefined ? inSmb.host : prevSmb.host).trim(),
                port: Math.max(1, Math.min(65535, parseInt(inSmb.port || prevSmb.port || 445, 10))),
                share: String(inSmb.share !== undefined ? inSmb.share : prevSmb.share).trim().replace(/^\/+|\/+$/g, ''),
                username: String(inSmb.username !== undefined ? inSmb.username : prevSmb.username).trim(),
                password: (inSmb.password !== undefined && String(inSmb.password).length > 0) ? String(inSmb.password) : (prevSmb.password || ''),
                domain: String(inSmb.domain !== undefined ? inSmb.domain : (prevSmb.domain || 'WORKGROUP')).trim() || 'WORKGROUP',
                subDir: sanitizeSmbSubDir(inSmb.subDir !== undefined ? inSmb.subDir : prevSmb.subDir),
                cameraIds: Array.isArray(inSmb.cameraIds) ? inSmb.cameraIds : (prevSmb.cameraIds || []),
                concurrency: Math.max(1, Math.min(6, parseInt(inSmb.concurrency || prevSmb.concurrency || 3, 10))),
                maxDays: Math.max(0, parseInt(inSmb.maxDays !== undefined ? inSmb.maxDays : (prevSmb.maxDays || 0), 10)),
                maxGb: Math.max(0, parseFloat(inSmb.maxGb !== undefined ? inSmb.maxGb : (prevSmb.maxGb ?? 400))),
                minFreeGb: Math.max(0, parseFloat(inSmb.minFreeGb !== undefined ? inSmb.minFreeGb : (prevSmb.minFreeGb ?? 100)))
            };

            if (mode === 'smb' && (!nextSmb.host || !nextSmb.share)) {
                return sendJson(res, { success: false, message: 'Vui lòng nhập đầy đủ IP Máy chủ SMB và tên Share!' });
            }
            const resolvedLocalPath = path.resolve(String(b.localPath || nvrConfig.storage.localPath || DEFAULT_LOCAL_REC_DIR).trim());
            if (mode === 'local' && !isAllowedLocalStoragePath(resolvedLocalPath)) {
                return sendJson(res, { success: false, message: 'Đường dẫn lưu trữ cục bộ phải nằm trong /media/, /share/ hoặc /mnt/!' }, 400);
            }

            nvrConfig.storage = {
                mode,
                bufferMode,
                localEnabled: (mode === 'local'),
                localPath: resolvedLocalPath,
                segmentSeconds: Math.max(30, Math.min(600, parseInt(b.segmentSeconds || nvrConfig.storage.segmentSeconds || 60, 10))),
                maxDays: Math.max(0, parseInt(b.maxDays !== undefined ? b.maxDays : (nvrConfig.storage.maxDays ?? 30), 10)),
                maxGb: Math.max(0, parseFloat(b.maxGb !== undefined ? b.maxGb : (nvrConfig.storage.maxGb ?? 400))),
                minFreeGb: Math.max(0, parseFloat(b.minFreeGb !== undefined ? b.minFreeGb : (nvrConfig.storage.minFreeGb ?? 20))),
                maxDiskPercent: Math.max(0, Math.min(98, parseFloat(b.maxDiskPercent !== undefined ? b.maxDiskPercent : (nvrConfig.storage.maxDiskPercent ?? 85)))),
                smb: nextSmb
            };

            if (mode === 'local' && !fs.existsSync(nvrConfig.storage.localPath)) {
                try { fs.mkdirSync(nvrConfig.storage.localPath, { recursive: true }); } catch (e) {
                    return sendJson(res, { success: false, message: `Không tạo được thư mục ${nvrConfig.storage.localPath}: ${e.message}` });
                }
            }
            smbCreatedFolders.clear();
            smbQuotaCache = { ts: 0, data: null };
            saveConfig();
            await probeExternalDiskHealth(true);
            if (mode === 'local' && isExternalMountAvailable()) refreshLocalStatsCache(true).catch(() => {});
            reconcileAllRecorders();
            pumpSmbQueue();
            const modeLabel = mode === 'smb' ? `NAS SMB (//${nextSmb.host}/${nextSmb.share}/${nextSmb.subDir})` : (mode === 'local' ? `Ổ cứng (${nvrConfig.storage.localPath})` : 'TẮT');
            addAudit('storage', `Lưu chế độ lưu trữ: ${modeLabel} · Nháp: ${getEffectiveBufferMode().toUpperCase()}`, clientIp);
            return sendJson(res, { success: true, message: `✅ Đã lưu cài đặt: ${modeLabel} · Ghi nháp: ${getEffectiveBufferMode().toUpperCase()}!` });
        }

        if (p === '/smb/check' && req.method === 'POST') {
            const b = await readBodyJson(req);
            const prevSmb = nvrConfig.storage.smb || defaultSmbConfig();
            const testCfg = {
                host: String(b.host || prevSmb.host || '').trim(),
                port: Math.max(1, Math.min(65535, parseInt(b.port || prevSmb.port || 445, 10))),
                share: String(b.share || prevSmb.share || '').trim().replace(/^\/+|\/+$/g, ''),
                username: String(b.username !== undefined ? b.username : prevSmb.username).trim(),
                password: (b.password && String(b.password).length > 0) ? String(b.password) : (prevSmb.password || ''),
                domain: String(b.domain || prevSmb.domain || 'WORKGROUP').trim() || 'WORKGROUP',
                subDir: sanitizeSmbSubDir(b.subDir || prevSmb.subDir)
            };
            const checkedAt = getVnNowParts().timeStr;
            const targetStr = `//${testCfg.host}/${testCfg.share}/${testCfg.subDir}`;
            const perms = { connect: false, mkdir: false, write: false, delete: false };
            let quota = null;
            let stepErr = '';

            // Bước 1: Kết nối & đọc dung lượng share
            try {
                quota = await fetchSmbQuota(testCfg, true);
                perms.connect = true;
            } catch (e) {
                return sendJson(res, {
                    success: false,
                    perms,
                    target: targetStr,
                    checkedAt,
                    message: `Không kết nối được NAS SMB: ${e.message}`
                });
            }

            // Bước 2: Kiểm tra tạo / mở thư mục con
            try {
                await ensureSmbDirPath(testCfg, testCfg.subDir);
                perms.mkdir = true;
            } catch (e) {
                stepErr = e.message || 'Không có quyền tạo thư mục';
                return sendJson(res, {
                    success: false,
                    quota,
                    perms,
                    target: targetStr,
                    checkedAt,
                    message: `Kết nối được share nhưng KHÔNG có quyền tạo/mở thư mục "${testCfg.subDir}": ${stepErr}`
                });
            }

            // Bước 3: Kiểm tra quyền GHI file (put riêng)
            const tmpDir = fs.existsSync('/dev/shm') ? '/dev/shm' : NVR_DATA_DIR;
            const localProbe = path.join(tmpDir, `.tbv_smb_probe_${Date.now()}`);
            const remoteProbe = `${testCfg.subDir}/.tbv_write_test_${Date.now()}`;
            try {
                fs.writeFileSync(localProbe, 'tbv_nvr_permission_test');
                await runSmbClient(testCfg, `put ${smbQuote(localProbe)} ${smbQuote(remoteProbe)}`, 15000);
                perms.write = true;
            } catch (e) {
                stepErr = e.message || 'Không có quyền ghi file';
                return sendJson(res, {
                    success: false,
                    quota,
                    perms,
                    target: targetStr,
                    checkedAt,
                    message: `Mở được thư mục nhưng KHÔNG có quyền GHI file vào ${targetStr}: ${stepErr}`
                });
            } finally {
                try { fs.unlinkSync(localProbe); } catch (_) {}
            }

            // Bước 4: Kiểm tra quyền XÓA file (del riêng) -> phát hiện rõ trường hợp có quyền ghi nhưng bị chặn xóa
            try {
                await runSmbClient(testCfg, `del ${smbQuote(remoteProbe)}`, 15000);
                perms.delete = true;
            } catch (e) {
                perms.delete = false;
                stepErr = e.message || 'Bị chặn quyền xóa file';
            }

            if (isSmbMode() && testCfg.host === prevSmb.host && testCfg.share === prevSmb.share) {
                smbQuotaCache = { ts: Date.now(), data: quota };
            }

            return sendJson(res, {
                success: true,
                quota,
                perms,
                writable: perms.write,
                deletable: perms.delete,
                deleteWarning: perms.write && !perms.delete,
                target: targetStr,
                checkedAt,
                message: perms.delete
                    ? `SMB OK — Đủ quyền Tạo thư mục, Ghi & Xóa file tại ${targetStr} (Tự động xóa đè hoạt động tốt)`
                    : `CẢNH BÁO: Có quyền GHI file nhưng KHÔNG CÓ QUYỀN XÓA (${stepErr})! Khi đầy ổ, TBV NVR sẽ KHÔNG tự xóa được file cũ để ghi đè — cần cấp thêm quyền Xóa (Delete/Full Control) cho tài khoản trên NAS.`
            });
        }

        if (p === '/smb/cleanup' && req.method === 'POST') {
            const r = await cleanupSmbStorage();
            addAudit('smb', `Dọn SMB thủ công: xóa ${r.deleted} file (${(r.freedBytes / 1048576).toFixed(1)} MB)`, clientIp);
            return sendJson(res, { success: true, ...r, message: `🧹 Đã xóa ${r.deleted} file cũ trong thư mục cam trên SMB (giải phóng ${(r.freedBytes / 1048576).toFixed(1)} MB)!` });
        }

        if (p === '/smb/sync-index' && req.method === 'POST') {
            if (!isSmbMode()) return sendJson(res, { success: false, message: 'Hãy lưu bật chế độ NAS SMB trước khi đồng bộ!' });
            const b = await readBodyJson(req);
            if (!smbSyncState.running) runFullSmbIndexSync(b.includeLiteNvr !== false);
            return sendJson(res, { success: true, syncState: smbSyncState, message: '🔄 Đã bắt đầu quét đồng bộ dữ liệu trên NAS SMB!' });
        }

        if (p === '/smb/sync-status' && req.method === 'GET') {
            return sendJson(res, { success: true, syncState: smbSyncState });
        }

        if (p === '/smb/retry-failed' && req.method === 'POST') {
            if (!isSmbMode()) return sendJson(res, { success: false, message: 'Chưa bật chế độ NAS SMB!' });
            let requeued = 0;
            const pending = smbFailedItems.splice(0, smbFailedItems.length);
            for (const item of pending) {
                if (item && item.filePath && fs.existsSync(item.filePath)) {
                    item.retries = 0;
                    enqueueSmbUpload(item);
                    requeued++;
                }
            }
            pumpSmbQueue();
            return sendJson(res, {
                success: true,
                requeued,
                message: requeued > 0 ? `🔄 Đã đưa ${requeued} file lỗi SMB vào hàng đợi đẩy lại!` : '✅ Không có file lỗi SMB nào.'
            });
        }

        if (p === '/storage/cleanup' && req.method === 'POST') {
            const r = await cleanupLocalStorage();
            addAudit('storage', `Dọn ổ cứng thủ công: xóa ${r.deleted} file`, clientIp);
            return sendJson(res, { success: true, ...r, message: `🧹 Đã dọn ${r.deleted} đoạn video (${(r.freedBytes / 1048576).toFixed(1)} MB)!` });
        }

        if (p === '/storage/check' && req.method === 'POST') {
            const b = await readBodyJson(req);
            const target = path.resolve(String(b.localPath || nvrConfig.storage.localPath || DEFAULT_LOCAL_REC_DIR).trim());
            if (!isAllowedLocalStoragePath(target)) {
                return sendJson(res, { success: false, message: 'Đường dẫn lưu trữ cục bộ phải nằm trong /media/, /share/ hoặc /mnt/!' }, 400);
            }
            const perms = { mkdir: false, write: false, delete: false };
            let errMsg = '';
            let isSeparateMount = false;
            const tf = path.join(target, `.tbv_write_test_${Date.now()}`);

            // Bước 1: Kiểm tra tạo/mở thư mục
            try {
                if (!target || target === '/') throw new Error('Đường dẫn thư mục không hợp lệ!');
                if (!fs.existsSync(target)) fs.mkdirSync(target, { recursive: true });
                perms.mkdir = true;
                try {
                    const rootDev = fs.statSync('/').dev;
                    const targetDev = fs.statSync(target).dev;
                    isSeparateMount = (rootDev !== targetDev);
                } catch (_) {}
            } catch (e) {
                errMsg = (e && e.message) ? e.message : 'Không mở/tạo được thư mục!';
            }

            // Bước 2: Kiểm tra quyền GHI file
            if (perms.mkdir) {
                try {
                    fs.writeFileSync(tf, 'tbv_nvr_permission_test');
                    perms.write = true;
                } catch (e) {
                    errMsg = (e && e.message) ? e.message : 'Không có quyền ghi file!';
                }
            }

            // Bước 3: Kiểm tra quyền XÓA file (tách riêng để báo rõ nếu bị chặn xóa)
            if (perms.write) {
                try {
                    fs.unlinkSync(tf);
                    perms.delete = true;
                } catch (e) {
                    perms.delete = false;
                    errMsg = (e && e.message) ? e.message : 'Bị chặn quyền xóa file (có thể thư mục đặt quyền append-only/sticky)!';
                }
            }

            const disk = getDiskStatSync(target);
            const checkedAt = getVnNowParts().timeStr;
            localStats.lastCheckAt = checkedAt;
            const okWrite = perms.write && disk.ok;
            let msg = '';
            if (!perms.mkdir) msg = `Không tạo/mở được thư mục ${target}: ${errMsg}`;
            else if (!perms.write) msg = `Mở được thư mục nhưng KHÔNG có quyền GHI file tại ${target}: ${errMsg}`;
            else if (!perms.delete) msg = `CẢNH BÁO: Có quyền GHI file nhưng KHÔNG CÓ QUYỀN XÓA tại ${target} (${errMsg})! Khi đầy ổ, TBV NVR sẽ KHÔNG tự xóa được file cũ để ghi đè.`;
            else msg = `Ổ CỨNG OK — Đủ quyền Tạo thư mục, Ghi & Xóa file tại ${target}`;

            return sendJson(res, {
                success: okWrite,
                perms,
                writable: perms.write,
                deletable: perms.delete,
                deleteWarning: perms.write && !perms.delete,
                isSeparateMount,
                target,
                disk,
                checkedAt,
                message: msg
            });
        }

        if (p === '/storage/rescan' && req.method === 'POST') {
            await refreshLocalStatsCache(true);
            return sendJson(res, {
                success: true,
                savedCount: localStats.savedCount,
                savedBytes: localStats.savedBytes,
                message: `✅ Đã quét ổ cứng: tìm thấy ${localStats.savedCount} đoạn video (${(localStats.savedBytes / 1073741824).toFixed(2)} GB)!`
            });
        }

        // 5. Google Drive: OAuth Device Flow + Kiểm tra + Cài đặt + Dọn dẹp + Tải bù
        if (p === '/gdrive/device-start' && req.method === 'POST') {
            const b = await readBodyJson(req);
            const clientId = String(b.clientId || nvrConfig.gdrive.clientId || '').trim();
            const clientSecret = String(b.clientSecret || nvrConfig.gdrive.clientSecret || '').trim();
            if (!clientId || !clientSecret) {
                return sendJson(res, { success: false, message: 'Vui lòng nhập đầy đủ OAuth Client ID và Client Secret (loại TVs and Limited Input devices)!' });
            }
            nvrConfig.gdrive.clientId = clientId;
            nvrConfig.gdrive.clientSecret = clientSecret;
            saveConfig();

            const form = new URLSearchParams({
                client_id: clientId,
                scope: 'https://www.googleapis.com/auth/drive.file'
            }).toString();
            const r = await httpsJsonRequest('https://oauth2.googleapis.com/device/code', 'POST', {
                'Content-Type': 'application/x-www-form-urlencoded'
            }, form);
            if (r.status !== 200 || !r.json || !r.json.device_code) {
                const detail = (r.json && (r.json.error_description || r.json.error)) || (r.raw ? r.raw.slice(0, 180) : `HTTP ${r.status}`);
                console.error('[TBV-NVR] Google /device/code failed:', r.status, detail);
                return sendJson(res, { success: false, message: `Lỗi Google (${r.status}): ${detail}. Hãy kiểm tra lại Client ID phải thuộc loại "TVs and Limited Input devices"!` });
            }
            gdrivePendingDeviceFlow = {
                device_code: r.json.device_code,
                expiresAt: Date.now() + (r.json.expires_in || 1800) * 1000
            };
            return sendJson(res, {
                success: true,
                user_code: r.json.user_code,
                verification_url: r.json.verification_url || 'https://www.google.com/device',
                interval: r.json.interval || 5
            });
        }

        if (p === '/gdrive/device-poll' && req.method === 'POST') {
            if (!gdrivePendingDeviceFlow || Date.now() > gdrivePendingDeviceFlow.expiresAt) {
                return sendJson(res, { success: false, expired: true, message: 'Mã thiết bị đã hết hạn, vui lòng tạo mã mới.' });
            }
            const form = new URLSearchParams({
                client_id: nvrConfig.gdrive.clientId,
                client_secret: nvrConfig.gdrive.clientSecret,
                device_code: gdrivePendingDeviceFlow.device_code,
                grant_type: 'urn:ietf:params:oauth:grant-type:device_code'
            }).toString();
            const r = await httpsJsonRequest('https://oauth2.googleapis.com/token', 'POST', {
                'Content-Type': 'application/x-www-form-urlencoded'
            }, form);
            if (r.json && r.json.refresh_token) {
                nvrConfig.gdrive.refreshToken = r.json.refresh_token;
                nvrConfig.gdrive.enabled = true;
                gdriveTokenCache = { accessToken: r.json.access_token || '', expiresAt: Date.now() + (r.json.expires_in || 3600) * 1000 };
                gdriveFolderCache.clear();
                gdrivePendingDeviceFlow = null;
                saveConfig();
                reconcileAllRecorders();
                const about = await fetchDriveAbout(true).catch(() => null);
                addAudit('gdrive', `Kết nối thành công Google Drive (${about?.email || 'OK'})`, clientIp);
                return sendJson(res, { success: true, connected: true, quota: about, message: '✅ Đã kết nối Google Drive thành công!' });
            }
            const errCode = (r.json && r.json.error) || '';
            if (errCode === 'authorization_pending' || errCode === 'slow_down') {
                return sendJson(res, { success: true, connected: false, pending: true });
            }
            return sendJson(res, { success: false, message: (r.json && (r.json.error_description || errCode)) || 'Chưa xác nhận quyền' });
        }

        if (p === '/gdrive/connect-token' && req.method === 'POST') {
            const b = await readBodyJson(req);
            const clientId = String(b.clientId || nvrConfig.gdrive.clientId || '').trim();
            const clientSecret = String(b.clientSecret || nvrConfig.gdrive.clientSecret || '').trim();
            const refreshToken = String(b.refreshToken || '').trim();
            if (!clientId || !clientSecret || !refreshToken) {
                return sendJson(res, { success: false, message: 'Thiếu Client ID, Client Secret hoặc Refresh Token!' });
            }
            nvrConfig.gdrive.clientId = clientId;
            nvrConfig.gdrive.clientSecret = clientSecret;
            nvrConfig.gdrive.refreshToken = refreshToken;
            gdriveTokenCache = { accessToken: '', expiresAt: 0 };
            gdriveFolderCache.clear();
            try {
                const about = await fetchDriveAbout(true);
                nvrConfig.gdrive.enabled = true;
                saveConfig();
                reconcileAllRecorders();
                addAudit('gdrive', `Kết nối Drive bằng Refresh Token (${about.email})`, clientIp);
                return sendJson(res, { success: true, quota: about, message: `✅ Đã kết nối Drive (${about.email})!` });
            } catch (e) {
                nvrConfig.gdrive.refreshToken = '';
                return sendJson(res, { success: false, message: `Token không hợp lệ: ${e.message}` });
            }
        }

        if (p === '/gdrive/disconnect' && req.method === 'POST') {
            nvrConfig.gdrive.refreshToken = '';
            nvrConfig.gdrive.enabled = false;
            gdriveTokenCache = { accessToken: '', expiresAt: 0 };
            gdriveQuotaCache = { ts: 0, data: null };
            gdriveFolderCache.clear();
            saveConfig();
            reconcileAllRecorders();
            addAudit('gdrive', 'Ngắt kết nối Google Drive', clientIp);
            return sendJson(res, { success: true, message: '🔓 Đã ngắt kết nối Google Drive (file cũ trên Drive vẫn được giữ nguyên).' });
        }

        if (p === '/gdrive/check' && req.method === 'POST') {
            try {
                const about = await fetchDriveAbout(true);
                const rootId = await ensureDriveFolder(nvrConfig.gdrive.rootFolderName || 'TBV_NVR', null);
                return sendJson(res, { success: true, quota: about, rootFolderId: rootId, message: `✅ Kết nối tốt (${about.email})` });
            } catch (e) {
                return sendJson(res, { success: false, message: `❌ Lỗi kết nối Drive: ${e.message}` });
            }
        }

        if (p === '/gdrive/settings' && req.method === 'POST') {
            const b = await readBodyJson(req);
            nvrConfig.gdrive.enabled = !!b.enabled && !!nvrConfig.gdrive.refreshToken;
            if (b.clientId) nvrConfig.gdrive.clientId = String(b.clientId).trim();
            if (b.clientSecret) nvrConfig.gdrive.clientSecret = String(b.clientSecret).trim();
            nvrConfig.gdrive.rootFolderName = String(b.rootFolderName || 'TBV_NVR').trim() || 'TBV_NVR';
            nvrConfig.gdrive.cameraIds = Array.isArray(b.cameraIds) ? b.cameraIds : [];
            nvrConfig.gdrive.maxGb = Math.max(0, parseFloat(b.maxGb || 0));
            nvrConfig.gdrive.minFreeMb = Math.max(0, parseFloat(b.minFreeMb || 2000));
            nvrConfig.gdrive.concurrency = Math.max(1, Math.min(8, parseInt(b.concurrency || 4, 10)));
            nvrConfig.gdrive.speedLimitMbps = Math.max(0, parseFloat(b.speedLimitMbps || 0));
            gdriveFolderCache.clear();
            saveConfig();
            reconcileAllRecorders();
            pumpDriveQueue();
            addAudit('gdrive', `Lưu cài đặt Drive: ${nvrConfig.gdrive.enabled ? 'BẬT' : 'TẮT'}, trần ${nvrConfig.gdrive.maxGb} GB`, clientIp);
            return sendJson(res, { success: true, message: '✅ Đã lưu cài đặt Google Drive!' });
        }

        if (p === '/gdrive/cleanup' && req.method === 'POST') {
            const r = await cleanupGoogleDrive();
            return sendJson(res, { success: true, ...r, message: `🧹 Đã xóa vĩnh viễn ${r.deleted} file cũ trên Google Drive!` });
        }

        if (p === '/gdrive/backfill' && req.method === 'POST') {
            const b = await readBodyJson(req);
            const fromD = safeDateStr(b.fromDate);
            const toD = safeDateStr(b.toDate);
            const camFilter = String(b.camId || '').trim();
            const existingSet = new Set(driveIndex.files.map(f => `${f.camId}|${f.dateStr}|${f.fileName}`));
            const localFiles = await scanLocalRecordingsAllAsync();
            let queued = 0;
            for (const f of localFiles) {
                if (f.dateStr < fromD || f.dateStr > toD) continue;
                const cam = nvrConfig.cameras.find(c => normalizeCamKey(c.name) === normalizeCamKey(f.camSlug) || c.id === f.camSlug);
                if (!cam) continue;
                if (camFilter && cam.id !== camFilter) continue;
                if (existingSet.has(`${cam.id}|${f.dateStr}|${f.fileName}`)) continue;
                enqueueDriveUpload({
                    filePath: f.full,
                    camId: cam.id,
                    camName: cam.name,
                    camSlug: f.camSlug,
                    dateStr: f.dateStr,
                    fileName: f.fileName,
                    size: f.size,
                    deleteAfterUpload: false
                });
                queued++;
            }
            return sendJson(res, { success: true, queued, message: `🔼 Đã đưa ${queued} đoạn video cũ vào hàng đợi tải lên Google Drive!` });
        }

        if (p === '/gdrive/sync-index' && req.method === 'POST') {
            if (!nvrConfig.gdrive.refreshToken) {
                return sendJson(res, { success: false, message: 'Chưa kết nối Google Drive!' });
            }
            const b = await readBodyJson(req);
            const includeLite = b.includeLiteNvr !== false;
            if (!driveSyncState.running) {
                runFullDriveIndexSync(includeLite);
            }
            return sendJson(res, { success: true, syncState: driveSyncState, message: '🔄 Đã bắt đầu quét đồng bộ dữ liệu Google Drive chạy ngầm!' });
        }

        if (p === '/gdrive/sync-status' && req.method === 'GET') {
            return sendJson(res, { success: true, syncState: driveSyncState });
        }

        if (p === '/gdrive/retry-failed' && req.method === 'POST') {
            if (!nvrConfig.gdrive.refreshToken || !nvrConfig.gdrive.enabled) {
                return sendJson(res, { success: false, message: 'Hãy bật sao lưu Google Drive trước khi thử lại!' });
            }
            let requeued = 0;
            const pending = driveFailedItems.splice(0, driveFailedItems.length);
            for (const item of pending) {
                if (item && item.filePath && fs.existsSync(item.filePath)) {
                    item.retries = 0;
                    enqueueDriveUpload(item);
                    requeued++;
                }
            }
            // Quét thêm thư mục hàng đợi (RAM / Ổ ngoài / Ổ đĩa) đề phòng còn file sót
            const qDirs = Array.from(new Set([getQueueDir(), UPLOAD_QUEUE_DIR, RAM_QUEUE_DIR]));
            for (const qd of qDirs) {
              try {
                if (!fs.existsSync(qd)) continue;
                for (const fn of fs.readdirSync(qd)) {
                    if (!fn.endsWith('.mp4')) continue;
                    const full = path.join(qd, fn);
                    if (driveQueue.some(x => x.filePath === full) || driveActiveMap.has(full)) continue;
                    const parts = fn.split('__');
                    if (parts.length < 3) continue;
                    const cam = nvrConfig.cameras.find(c => c.id === parts[0]);
                    if (!cam) continue;
                    const st = fs.statSync(full);
                    enqueueDriveUpload({
                        filePath: full,
                        camId: cam.id,
                        camName: cam.name,
                        camSlug: sanitizeFolderName(cam.name, cam.id),
                        dateStr: safeDateStr(parts[1]),
                        fileName: parts.slice(2).join('__'),
                        size: st.size,
                        deleteAfterUpload: true,
                        retries: 0
                    });
                    retainTempQueueFile(full, 1);
                    requeued++;
                }
              } catch (_) {}
            }
            pumpDriveQueue();
            const msg = requeued > 0
                ? `🔄 Đã đưa ${requeued} file lỗi vào hàng đợi tải lại!`
                : '✅ Không có file lỗi nào cần tải lại.';
            return sendJson(res, { success: true, requeued, message: msg });
        }

        // 6. Xem lại (Playback) theo Camera + Ngày + Nguồn (auto / local / drive)
        if (p === '/playback/list' && req.method === 'GET') {
            const camId = String(u.searchParams.get('camId') || '').trim();
            const dateStr = safeDateStr(u.searchParams.get('date'));
            const source = String(u.searchParams.get('source') || 'auto');
            const forceDriveScan = u.searchParams.get('refreshDrive') === '1';
            const cam = nvrConfig.cameras.find(c => c.id === camId);
            if (!cam) return sendJson(res, { success: false, message: 'Không tìm thấy camera!' });

            const segments = await collectPlaybackSegmentsForDay(cam, dateStr, source, forceDriveScan);
            const dayAi = aiEvents.filter(e => e.camId === cam.id && e.dateStr === dateStr);
            const segSec = Math.max(30, Math.min(600, parseInt(nvrConfig.storage.segmentSeconds || 60, 10)));
            for (const seg of segments) {
                const hits = dayAi.filter(e => e.startSec >= (seg.startSec - 5) && e.startSec < (seg.startSec + segSec));
                if (hits.length) {
                    seg.aiCount = hits.length;
                    seg.aiLabels = Array.from(new Set(hits.flatMap(h => h.labels || [])));
                } else {
                    seg.aiCount = 0;
                    seg.aiLabels = [];
                }
            }
            const aiMarkers = dayAi.map(e => ({
                id: e.id,
                startSec: e.startSec,
                timeLabel: e.timeLabel,
                summary: e.summary,
                labels: e.labels || [],
                topScore: e.topScore || 0
            }));
            return sendJson(res, { success: true, camId: cam.id, camName: cam.name, dateStr, source, segments, aiMarkers });
        }

        if (p === '/playback/export-start' && req.method === 'POST') {
            const b = await readBodyJson(req);
            const camId = String(b.camId || '').trim();
            const dateStr = safeDateStr(b.date);
            const source = String(b.source || 'auto');
            const startSec = Math.max(0, Math.min(86399, parseInt(b.startSec ?? 0, 10)));
            const endSec = Math.max(0, Math.min(86400, parseInt(b.endSec ?? 0, 10)));
            const compatH264 = !!b.compatH264;

            const cam = nvrConfig.cameras.find(c => c.id === camId);
            if (!cam) return sendJson(res, { success: false, message: 'Không tìm thấy camera!' });
            if (endSec <= startSec) {
                return sendJson(res, { success: false, message: 'Giờ kết thúc phải lớn hơn giờ bắt đầu!' });
            }

            const allSegs = await collectPlaybackSegmentsForDay(cam, dateStr, source, false);
            const selected = allSegs.filter(s => s.startSec >= (startSec - 5) && s.startSec < endSec);
            if (!selected.length) {
                return sendJson(res, { success: false, message: 'Không có đoạn video nào trong khoảng thời gian đã chọn!' });
            }

            const maxClips = (getEffectiveBufferMode() === 'ram') ? 25 : 90;
            if (selected.length > maxClips) {
                return sendJson(res, {
                    success: false,
                    message: `Khoảng chọn có ${selected.length} đoạn, vượt giới hạn tối đa ${maxClips} đoạn mỗi lần ghép! Hãy thu ngắn khoảng giờ.`
                });
            }

            cleanupOldExports();
            const jobId = `exp_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
            const camSafe = sanitizeSlug(cam.name, cam.id);
            const firstLabel = fmtSecHHMM(selected[0].startSec);
            const lastLabel = fmtSecHHMM(endSec);
            const fileName = `${camSafe}_${dateStr}_${firstLabel}_den_${lastLabel}${compatH264 ? '_H264' : ''}.mp4`;
            const estimatedBytes = selected.reduce((a, s) => a + Number(s.size || 0), 0);

            const job = {
                id: jobId,
                status: 'running',
                progressPct: 5,
                progressText: `Đang khởi tạo ghép ${selected.length} đoạn video...`,
                totalClips: selected.length,
                readyClips: 0,
                filePath: '',
                fileName,
                size: 0,
                estimatedBytes,
                error: '',
                createdAt: Date.now(),
                updatedAt: Date.now()
            };
            exportJobs.set(jobId, job);
            addAudit('export', `Ghép ${selected.length} đoạn (${cam.name} · ${dateStr} ${firstLabel}->${lastLabel})`, clientIp);
            runMultiClipExportJob(job, cam, dateStr, source, selected, compatH264);

            return sendJson(res, {
                success: true,
                jobId,
                totalClips: selected.length,
                estimatedBytes,
                fileName
            });
        }

        if (p === '/playback/export-status' && req.method === 'GET') {
            const jobId = String(u.searchParams.get('jobId') || '').trim();
            const job = exportJobs.get(jobId);
            if (!job) return sendJson(res, { success: false, message: 'Không tìm thấy tác vụ ghép video hoặc file đã hết hạn.' }, 404);
            return sendJson(res, {
                success: true,
                job: {
                    id: job.id,
                    status: job.status,
                    progressPct: job.progressPct,
                    progressText: job.progressText,
                    totalClips: job.totalClips,
                    readyClips: job.readyClips,
                    fileName: job.fileName,
                    size: job.size,
                    estimatedBytes: job.estimatedBytes,
                    error: job.error
                }
            });
        }

        if (p === '/playback/export-cancel' && req.method === 'POST') {
            const b = await readBodyJson(req);
            const jobId = String(b.jobId || '').trim();
            const job = exportJobs.get(jobId);
            if (!job) return sendJson(res, { success: true, message: 'Tác vụ đã kết thúc.' });
            job.cancelled = true;
            job.status = 'error';
            job.error = 'Đã hủy bởi người dùng';
            job.progressText = '⏹️ Đã hủy ghép video.';
            job.updatedAt = Date.now();
            if (job.proc) {
                try { job.proc.kill('SIGKILL'); } catch (_) {}
                job.proc = null;
            }
            return sendJson(res, { success: true, message: '⏹️ Đã hủy tác vụ ghép video.' });
        }

        if (p === '/playback/export-file' && req.method === 'GET') {
            const jobId = String(u.searchParams.get('jobId') || '').trim();
            const job = exportJobs.get(jobId);
            if (!job || job.status !== 'done' || !job.filePath || !fs.existsSync(job.filePath)) {
                return sendJson(res, { success: false, message: 'File video ghép chưa sẵn sàng hoặc đã tự động dọn!' }, 404);
            }
            job.updatedAt = Date.now();
            return streamVideoWithRange(req, res, job.filePath, job.fileName);
        }

        if (p === '/playback/video' && req.method === 'GET') {
            const camId = String(u.searchParams.get('camId') || '').trim();
            const dateStr = safeDateStr(u.searchParams.get('date'));
            const fileName = path.basename(String(u.searchParams.get('file') || ''));
            const driveFileId = String(u.searchParams.get('driveFileId') || '').trim();
            const smbRelPath = String(u.searchParams.get('smbRelPath') || '').trim();
            const source = String(u.searchParams.get('source') || 'auto');
            const download = u.searchParams.get('download') === '1';
            const transcode = u.searchParams.get('transcode') === '1';
            const hevcOk = u.searchParams.get('hevc') === '1';
            const isIos = u.searchParams.get('ios') === '1';

            const cam = nvrConfig.cameras.find(c => c.id === camId);
            if (!cam) return sendJson(res, { success: false, message: 'Camera không hợp lệ' }, 404);

            const camFolderVn = sanitizeFolderName(cam.name, cam.id);
            const camSlugOld = sanitizeSlug(cam.name, cam.id);
            const baseDateDir = path.join(nvrConfig.storage.localPath || DEFAULT_LOCAL_REC_DIR, dateStr);
            const candidates = [
                path.join(baseDateDir, camFolderVn, fileName),
                path.join(baseDateDir, camSlugOld, fileName)
            ];
            let foundLocal = candidates.find(p0 => fileName.endsWith('.mp4') && fs.existsSync(p0)) || '';
            if (!foundLocal && fileName.endsWith('.mp4') && fs.existsSync(baseDateDir)) {
                const cKey = normalizeCamKey(cam.name);
                try {
                    for (const sub of fs.readdirSync(baseDateDir)) {
                        if (normalizeCamKey(sub) === cKey) {
                            const cand = path.join(baseDateDir, sub, fileName);
                            if (fs.existsSync(cand)) { foundLocal = cand; break; }
                        }
                    }
                } catch (_) {}
            }

            let resolvedFile = '';
            if (source !== 'drive' && foundLocal) {
                resolvedFile = foundLocal;
            } else if (source !== 'drive' && smbRelPath && isSmbMode()) {
                try {
                    resolvedFile = await downloadSmbFileToCache(smbRelPath);
                } catch (_) {
                    if (source === 'auto' && driveFileId) resolvedFile = await downloadDriveFileToCache(driveFileId);
                }
            } else if (driveFileId) {
                resolvedFile = await downloadDriveFileToCache(driveFileId);
            }
            if (!resolvedFile) return sendJson(res, { success: false, message: 'Không tìm thấy đoạn video!' }, 404);

            if (download) {
                // Tải clip về máy: luôn giữ nguyên bản file gốc (H.265/H.264 độ phân giải gốc)
                return streamVideoWithRange(req, res, resolvedFile, `${camSlugOld}_${fileName}`);
            }

            // Xem lại siêu tốc:
            // 1. File H.264 gốc -> phát thẳng bằng HTTP Range tức thì
            // 2. File H.265 trên iPhone/Safari (hevc=1) -> remux sang hvc1 mất 0.05s, 0% CPU
            // 3. File H.265 trên Chrome/PC/Android -> nếu đã có bản đệm H.264 thì phát ngay; chưa có thì stream fMP4 tức thì (~0.4s lên hình!)
            const vInfo = await probeVideoFile(resolvedFile);
            if (!transcode && isBrowserSafeH264(vInfo)) {
                return streamVideoWithRange(req, res, resolvedFile, null);
            }
            if (!transcode && hevcOk && (vInfo.codec === 'hevc' || vInfo.codec === 'h265')) {
                try {
                    const hvcFile = await ensureHvc1RemuxCache(resolvedFile);
                    return streamVideoWithRange(req, res, hvcFile, null);
                } catch (_) {}
            }

            const cachedH264 = getH264CachePath(resolvedFile);
            if (fs.existsSync(cachedH264) && fs.statSync(cachedH264).size > 4096) {
                return streamVideoWithRange(req, res, cachedH264, null);
            }
            const rangeHdr = String(req.headers.range || '');
            const isInitialByte = !rangeHdr || /^bytes=0-\d*$/.test(rangeHdr);
            if (!isIos && isInitialByte) {
                return streamH264PlaybackInstant(req, res, resolvedFile);
            }
            const playFile = await ensureH264PlaybackCache(resolvedFile, 2);
            return streamVideoWithRange(req, res, playFile, null);
        }

        // 6B. Tải trước ngầm (Prefetch) đoạn kế tiếp -> chuyển đoạn chỉ mất 0.1 giây
        if (p === '/playback/prefetch' && req.method === 'POST') {
            const b = await readBodyJson(req);
            const driveFileId = String(b.driveFileId || '').trim();
            const smbRelPath = String(b.smbRelPath || '').trim();
            const camId = String(b.camId || '').trim();
            const dateStr = safeDateStr(b.date);
            const fileName = path.basename(String(b.file || ''));
            const hevcOk = !!b.hevc;
            const transcode = !!b.transcode;

            // Trả kết quả ngay, chạy ngầm tải và chuyển mã sẵn với 1 thread nhẹ CPU
            sendJson(res, { success: true });
            (async () => {
                try {
                    const cam = nvrConfig.cameras.find(c => c.id === camId);
                    let srcFile = '';
                    if (cam && fileName.endsWith('.mp4')) {
                        const baseDateDir = path.join(nvrConfig.storage.localPath || DEFAULT_LOCAL_REC_DIR, dateStr);
                        const cands = [
                            path.join(baseDateDir, sanitizeFolderName(cam.name, cam.id), fileName),
                            path.join(baseDateDir, sanitizeSlug(cam.name, cam.id), fileName)
                        ];
                        srcFile = cands.find(x => fs.existsSync(x)) || '';
                    }
                    if (!srcFile && smbRelPath && isSmbMode()) {
                        try { srcFile = await downloadSmbFileToCache(smbRelPath); } catch (_) {}
                    }
                    if (!srcFile && driveFileId) {
                        srcFile = await downloadDriveFileToCache(driveFileId);
                    }
                    if (!srcFile) return;
                    const vInfo = await probeVideoFile(srcFile);
                    if (!transcode && isBrowserSafeH264(vInfo)) return;
                    if (!transcode && hevcOk && (vInfo.codec === 'hevc' || vInfo.codec === 'h265')) {
                        await ensureHvc1RemuxCache(srcFile);
                    } else {
                        await ensureH264PlaybackCache(srcFile, 1);
                    }
                } catch (_) {}
            })();
            return;
        }

        // 7. Cài đặt Telegram + Gửi thử + Nhật ký + Xuất/Nhập cấu hình
        if (p === '/notify' && req.method === 'POST') {
            const b = await readBodyJson(req);
            nvrConfig.notify = {
                telegramEnabled: !!b.telegramEnabled,
                botToken: b.botToken !== undefined ? String(b.botToken).trim() : nvrConfig.notify.botToken,
                chatId: String(b.chatId || '').trim(),
                alertOffline: b.alertOffline !== false,
                offlineDelaySec: Math.max(30, parseInt(b.offlineDelaySec || 60, 10)),
                alertDisk: b.alertDisk !== false,
                diskWarnPct: Math.max(50, Math.min(98, parseInt(b.diskWarnPct || 85, 10))),
                diskCritPct: Math.max(60, Math.min(99, parseInt(b.diskCritPct || 95, 10)))
            };
            saveConfig();
            addAudit('notify', `Cập nhật thông báo Telegram: ${nvrConfig.notify.telegramEnabled ? 'BẬT' : 'TẮT'}`, clientIp);
            return sendJson(res, { success: true, message: '✅ Đã lưu cài đặt thông báo!' });
        }

        if (p === '/notify/test' && req.method === 'POST') {
            const r = await sendTelegramAlert(`✅ [TBV NVR] Kết nối Telegram thành công!\nThời gian: ${getVnNowParts().fullStr}\nSố camera: ${nvrConfig.cameras.length}`);
            return sendJson(res, { success: !!r.ok, message: r.ok ? '✅ Đã gửi tin nhắn thử tới Telegram!' : `❌ Lỗi gửi Telegram: ${r.description || r.message || 'Kiểm tra Bot Token & Chat ID'}` });
        }

        if (p === '/ai/settings' && req.method === 'POST') {
            const b = await readBodyJson(req);
            const prev = nvrConfig.ai || defaultConfig().ai;
            nvrConfig.ai = {
                ...prev,
                enabled: b.enabled !== undefined ? !!b.enabled : prev.enabled,
                cameraIds: Array.isArray(b.cameraIds) ? b.cameraIds.map(String) : prev.cameraIds,
                detectPerson: b.detectPerson !== undefined ? !!b.detectPerson : prev.detectPerson,
                detectBike: b.detectBike !== undefined ? !!b.detectBike : prev.detectBike,
                detectCar: b.detectCar !== undefined ? !!b.detectCar : prev.detectCar,
                detectPet: b.detectPet !== undefined ? !!b.detectPet : prev.detectPet,
                confidence: Math.max(20, Math.min(95, parseInt(b.confidence ?? prev.confidence ?? 50, 10))),
                cooldownSec: Math.max(5, Math.min(600, parseInt(b.cooldownSec ?? prev.cooldownSec ?? 45, 10))),
                intervalSec: Math.max(0.5, Math.min(10, parseFloat(b.intervalSec ?? prev.intervalSec ?? 1.5))),
                motionSensitivity: ['low', 'medium', 'high'].includes(b.motionSensitivity) ? b.motionSensitivity : (prev.motionSensitivity || 'medium'),
                telegramPhoto: b.telegramPhoto !== undefined ? !!b.telegramPhoto : prev.telegramPhoto,
                scheduleMode: b.scheduleMode === 'window' ? 'window' : 'always',
                scheduleStart: String(b.scheduleStart || prev.scheduleStart || '22:00').slice(0, 5),
                scheduleEnd: String(b.scheduleEnd || prev.scheduleEnd || '06:00').slice(0, 5),
                maxEvents: Math.max(20, Math.min(500, parseInt(b.maxEvents ?? prev.maxEvents ?? 200, 10))),
                zoneEnabled: b.zoneEnabled !== undefined ? !!b.zoneEnabled : !!prev.zoneEnabled,
                zones: (b.zones && typeof b.zones === 'object') ? b.zones : (prev.zones || {}),
                faceEnabled: b.faceEnabled !== undefined ? !!b.faceEnabled : !!prev.faceEnabled,
                faceAlertStrangerOnly: b.faceAlertStrangerOnly !== undefined ? !!b.faceAlertStrangerOnly : !!prev.faceAlertStrangerOnly,
                faceThreshold: Math.max(20, Math.min(85, parseInt(b.faceThreshold ?? prev.faceThreshold ?? 38, 10))),
                loiteringEnabled: b.loiteringEnabled !== undefined ? !!b.loiteringEnabled : !!prev.loiteringEnabled,
                loiteringSec: Math.max(5, Math.min(600, parseInt(b.loiteringSec ?? prev.loiteringSec ?? 30, 10)))
            };
            saveConfig();
            reconcileAiWorker();
            addAudit('ai', `Cập nhật AI (${nvrConfig.ai.enabled ? 'BẬT' : 'TẮT'}, ${nvrConfig.ai.cameraIds.length} cam)`, clientIp);
            return sendJson(res, {
                success: true,
                message: nvrConfig.ai.enabled
                    ? `✅ Đã bật & lưu cài đặt AI cho ${nvrConfig.ai.cameraIds.length} camera!`
                    : '✅ Đã tắt AI nền (0% CPU) — GPU Intel VAAPI vẫn chạy bình thường!'
            });
        }

        if (p === '/ai/test' && req.method === 'POST') {
            const b = await readBodyJson(req);
            const camId = String(b.camId || '').trim();
            const sendTg = !!b.sendTelegram;
            const cam = nvrConfig.cameras.find(c => c.id === camId) || nvrConfig.cameras[0];
            if (!cam) return sendJson(res, { success: false, message: 'Chưa có camera nào để quét thử!' });
            if (!isAiEnvironmentReady()) {
                return sendJson(res, { success: false, message: 'Chưa tìm thấy môi trường Python AI, model yolov8n.onnx hoặc nvr_ai_worker.py!' });
            }
            const vn = getVnNowParts();
            const testFile = path.join(AI_EVENTS_DIR, '_test_latest.jpg');
            const frameUrls = [
                `http://${GO2RTC_HOST}:${GO2RTC_API_PORT}/api/frame.jpeg?src=${encodeURIComponent(cam.id + '_sub')}`,
                `http://${GO2RTC_HOST}:${GO2RTC_API_PORT}/api/frame.jpeg?src=${encodeURIComponent(cam.id + '_main')}`
            ];
            const stamp = `TEST ${sanitizeSlug(cam.name, cam.id)} | ${vn.dateIso} ${String(vn.hour).padStart(2, '0')}:${String(vn.min).padStart(2, '0')}:${String(vn.sec).padStart(2, '0')}`;
            const r = await callAiWorkerScan({
                camId: cam.id,
                frameUrls,
                groups: getAiEnabledGroups(),
                confidence: Math.max(0.2, Math.min(0.95, Number((nvrConfig.ai && nvrConfig.ai.confidence) ?? 50) / 100)),
                motionMinRatio: 0.001,
                force: true,
                savePath: testFile,
                stamp,
                zoneEnabled: !!(nvrConfig.ai && nvrConfig.ai.zoneEnabled),
                zonePoints: (nvrConfig.ai && nvrConfig.ai.zones && Array.isArray(nvrConfig.ai.zones[cam.id])) ? nvrConfig.ai.zones[cam.id] : null,
                faceEnabled: !!(nvrConfig.ai && nvrConfig.ai.faceEnabled),
                faceAlertStrangerOnly: false,
                faceThreshold: Math.max(0.20, Math.min(0.85, Number((nvrConfig.ai && nvrConfig.ai.faceThreshold) ?? 38) / 100)),
                loiteringEnabled: false
            });
            if (!r || !r.ok) {
                return sendJson(res, { success: false, message: '❌ Lỗi quét AI: ' + ((r && r.error) || 'Không rõ') });
            }
            if (r.inferMs) aiRuntime.lastInferMs = Math.round(r.inferMs);
            const dets = Array.isArray(r.detections) ? r.detections : [];
            const evt = recordAiEvent(cam, dets, r.saved ? testFile : '', r.inferMs, true);
            let tgMsg = '';
            if (sendTg && r.saved && fs.existsSync(testFile)) {
                const cap = `🧪 [TBV NVR AI - QUÉT THỬ]\n📷 Camera: ${cam.name}\n🔎 Kết quả: ${dets.length ? evt.summary : 'Không thấy Người/Xe trong khung hình'}\n⏱️ Tốc độ AI: ${evt.inferMs}ms · GPU VAAPI: ${isVaapiAvailable() ? 'Đang bật' : 'Không có'}`;
                const tgr = await sendTelegramPhoto(testFile, cap);
                tgMsg = tgr.ok ? ' · Đã gửi ảnh thử sang Telegram!' : ` · Lỗi Telegram: ${tgr.description || tgr.message || 'Kiểm tra Bot Token/Chat ID'}`;
            }
            if (!nvrConfig.ai || !nvrConfig.ai.enabled) {
                setTimeout(() => { if (!nvrConfig.ai || !nvrConfig.ai.enabled) stopAiWorker(); }, 30000);
            }
            return sendJson(res, {
                success: true,
                camName: cam.name,
                detections: dets,
                summary: dets.length ? evt.summary : 'Không phát hiện đối tượng nào trong khung hình hiện tại',
                inferMs: evt.inferMs,
                imageUrl: r.saved ? `/api/nvr/ai/event-image?id=test_latest&t=${Date.now()}` : '',
                message: (dets.length
                    ? `✅ Phát hiện: ${evt.summary} (${evt.topScore}% · ${evt.inferMs}ms)`
                    : `✅ AI chạy OK (${evt.inferMs}ms) — Hiện khung hình trống, chưa có Người/Xe`) + tgMsg
            });
        }

        if (p === '/ai/events' && req.method === 'GET') {
            const limit = Math.max(1, Math.min(100, parseInt(u.searchParams.get('limit') || '40', 10)));
            const camFilter = String(u.searchParams.get('camId') || '').trim();
            const filtered = camFilter ? aiEvents.filter(e => e.camId === camFilter) : aiEvents;
            const list = filtered.slice(0, limit).map(e => ({
                id: e.id,
                ts: e.ts,
                dateStr: e.dateStr,
                timeLabel: e.timeLabel,
                startSec: e.startSec,
                camId: e.camId,
                camName: e.camName,
                labels: e.labels || [],
                summary: e.summary,
                topScore: e.topScore || 0,
                inferMs: e.inferMs || 0,
                hasImage: !!(e.imagePath && fs.existsSync(e.imagePath)),
                imageUrl: (e.imagePath && fs.existsSync(e.imagePath)) ? `/api/nvr/ai/event-image?id=${encodeURIComponent(e.id)}` : ''
            }));
            return sendJson(res, { success: true, events: list, total: filtered.length, totalAll: aiEvents.length });
        }

        if (p === '/ai/event-image' && req.method === 'GET') {
            const id = String(u.searchParams.get('id') || '').trim();
            let fp = '';
            if (id === 'test_latest') {
                fp = path.join(AI_EVENTS_DIR, '_test_latest.jpg');
            } else {
                const evt = aiEvents.find(e => e.id === id);
                if (evt && evt.imagePath) fp = evt.imagePath;
            }
            if (!fp || !fs.existsSync(fp)) {
                return sendJson(res, { success: false, message: 'Không tìm thấy ảnh sự kiện AI!' }, 404);
            }
            const buf = fs.readFileSync(fp);
            res.writeHead(200, {
                'Content-Type': 'image/jpeg',
                'Content-Length': buf.length,
                'Cache-Control': 'private, max-age=300'
            });
            return res.end(buf);
        }

        if (p === '/ai/snapshot' && req.method === 'GET') {
            const camId = String(u.searchParams.get('camId') || '').trim();
            const cam = nvrConfig.cameras.find(c => c.id === camId) || nvrConfig.cameras[0];
            if (!cam) return sendJson(res, { success: false, message: 'Không tìm thấy camera!' }, 404);
            const tryUrls = [
                `http://${GO2RTC_HOST}:${GO2RTC_API_PORT}/api/frame.jpeg?src=${encodeURIComponent(cam.id + '_sub')}`,
                `http://${GO2RTC_HOST}:${GO2RTC_API_PORT}/api/frame.jpeg?src=${encodeURIComponent(cam.id + '_main')}`
            ];
            for (const snapUrl of tryUrls) {
                const buf = await new Promise((resolve) => {
                    const reqSnap = http.get(snapUrl, { timeout: 5000 }, (rSnap) => {
                        if (rSnap.statusCode !== 200) { rSnap.resume(); return resolve(null); }
                        const chunks = [];
                        rSnap.on('data', c => chunks.push(c));
                        rSnap.on('end', () => resolve(Buffer.concat(chunks)));
                    });
                    reqSnap.on('timeout', () => { reqSnap.destroy(); resolve(null); });
                    reqSnap.on('error', () => resolve(null));
                });
                if (buf && buf.length > 512) {
                    res.writeHead(200, { 'Content-Type': 'image/jpeg', 'Content-Length': buf.length, 'Cache-Control': 'no-store' });
                    return res.end(buf);
                }
            }
            return sendJson(res, { success: false, message: 'Không chụp được ảnh từ camera!' }, 502);
        }

        if (p === '/ai/zones' && req.method === 'POST') {
            const b = await readBodyJson(req);
            const camId = String(b.camId || '').trim();
            if (!camId || !nvrConfig.cameras.some(c => c.id === camId)) {
                return sendJson(res, { success: false, message: 'Camera không hợp lệ!' });
            }
            if (!nvrConfig.ai) nvrConfig.ai = defaultConfig().ai;
            if (!nvrConfig.ai.zones || typeof nvrConfig.ai.zones !== 'object') nvrConfig.ai.zones = {};
            const pts = Array.isArray(b.points) ? b.points.filter(pt => Array.isArray(pt) && pt.length === 2).map(pt => [
                Math.max(0, Math.min(1, Number(pt[0]))),
                Math.max(0, Math.min(1, Number(pt[1])))
            ]) : [];
            if (pts.length >= 3) {
                nvrConfig.ai.zones[camId] = pts;
            } else {
                delete nvrConfig.ai.zones[camId];
            }
            saveConfig();
            addAudit('ai', pts.length >= 3 ? `Lưu vùng báo động (${pts.length} điểm) cho cam ${camId}` : `Xóa vùng báo động cho cam ${camId}`, clientIp);
            return sendJson(res, {
                success: true,
                zones: nvrConfig.ai.zones,
                message: pts.length >= 3 ? `✅ Đã lưu vùng báo động (${pts.length} điểm)!` : '✅ Đã xóa vùng báo động (quét toàn khung hình).'
            });
        }

        if (p === '/ai/faces' && req.method === 'GET') {
            const list = aiFaces.map(f => ({
                id: f.id,
                name: f.name,
                createdAt: f.createdAt || 0,
                imageUrl: `/api/nvr/ai/face-image?id=${encodeURIComponent(f.id)}`
            }));
            return sendJson(res, {
                success: true,
                faceReady: !!aiRuntime.faceReady,
                faceErr: aiRuntime.faceErr || '',
                faces: list
            });
        }

        if (p === '/ai/face-image' && req.method === 'GET') {
            const id = String(u.searchParams.get('id') || '').trim();
            const f = aiFaces.find(x => x.id === id);
            if (!f || !f.imagePath || !fs.existsSync(f.imagePath)) {
                return sendJson(res, { success: false, message: 'Không tìm thấy ảnh khuôn mặt!' }, 404);
            }
            const buf = fs.readFileSync(f.imagePath);
            res.writeHead(200, { 'Content-Type': 'image/jpeg', 'Content-Length': buf.length, 'Cache-Control': 'private, max-age=3600' });
            return res.end(buf);
        }

        if (p === '/ai/faces/add' && req.method === 'POST') {
            const b = await readBodyJson(req);
            const name = String(b.name || '').trim().slice(0, 40);
            const imgB64 = String(b.imageBase64 || '').trim();
            if (!name) return sendJson(res, { success: false, message: 'Vui lòng nhập tên người nhà!' });
            if (!imgB64) return sendJson(res, { success: false, message: 'Vui lòng chọn ảnh khuôn mặt!' });

            const cleaned = imgB64.replace(/^data:image\/[a-zA-Z0-9+.-]+;base64,/, '');
            const buf = Buffer.from(cleaned, 'base64');
            if (!buf || buf.length < 1024) {
                return sendJson(res, { success: false, message: 'Dữ liệu ảnh không hợp lệ!' });
            }
            if (!fs.existsSync(AI_FACES_DIR)) fs.mkdirSync(AI_FACES_DIR, { recursive: true, mode: 0o700 });
            const faceId = `face_${Date.now()}_${crypto.randomBytes(3).toString('hex')}`;
            const imgPath = path.join(AI_FACES_DIR, `${faceId}.jpg`);
            fs.writeFileSync(imgPath, buf, { mode: 0o600 });

            const extRes = await callAiWorkerCmd('extract_face', { imagePath: imgPath }, 15000);
            if (!extRes || !extRes.ok || !Array.isArray(extRes.embedding)) {
                try { fs.unlinkSync(imgPath); } catch (_) {}
                return sendJson(res, { success: false, message: '❌ ' + ((extRes && extRes.error) || 'Không nhận diện được khuôn mặt trong ảnh!') });
            }

            const rec = {
                id: faceId,
                name,
                imagePath: imgPath,
                embedding: extRes.embedding,
                createdAt: Date.now()
            };
            aiFaces.unshift(rec);
            saveAiFaces();
            const rl = await callAiWorkerCmd('reload_faces', {}, 8000);
            if (rl && typeof rl.faceReady === 'boolean') aiRuntime.faceReady = rl.faceReady;
            aiRuntime.faceCount = aiFaces.length;
            addAudit('ai', `Thêm ảnh khuôn mặt người nhà: ${name}`, clientIp);
            return sendJson(res, {
                success: true,
                face: { id: rec.id, name: rec.name, createdAt: rec.createdAt, imageUrl: `/api/nvr/ai/face-image?id=${encodeURIComponent(rec.id)}` },
                message: `✅ Đã học xong khuôn mặt "${name}"!`
            });
        }

        if (p.startsWith('/ai/faces/') && req.method === 'DELETE') {
            const id = decodeURIComponent(p.slice('/ai/faces/'.length)).trim();
            const idx = aiFaces.findIndex(x => x.id === id);
            if (idx === -1) return sendJson(res, { success: false, message: 'Không tìm thấy ảnh khuôn mặt!' }, 404);
            const [removed] = aiFaces.splice(idx, 1);
            if (removed && removed.imagePath) {
                try { if (fs.existsSync(removed.imagePath)) fs.unlinkSync(removed.imagePath); } catch (_) {}
            }
            saveAiFaces();
            if (aiRuntime.proc && aiRuntime.ready) {
                await callAiWorkerCmd('reload_faces', {}, 8000);
            }
            aiRuntime.faceCount = aiFaces.length;
            addAudit('ai', `Xóa ảnh khuôn mặt: ${removed.name}`, clientIp);
            return sendJson(res, { success: true, message: `🗑️ Đã xóa ảnh khuôn mặt "${removed.name}"!` });
        }

        if (p === '/ai/clear' && req.method === 'POST') {
            for (const e of aiEvents) {
                if (e.imagePath) { try { if (fs.existsSync(e.imagePath)) fs.unlinkSync(e.imagePath); } catch (_) {} }
            }
            aiEvents = [];
            saveAiEvents();
            addAudit('ai', 'Đã xóa toàn bộ nhật ký sự kiện AI', clientIp);
            return sendJson(res, { success: true, message: '✅ Đã dọn sạch toàn bộ nhật ký & ảnh sự kiện AI!' });
        }

        if (p === '/audit' && req.method === 'GET') {
            return sendJson(res, { success: true, logs: auditLogs.slice(0, 100) });
        }

        if (p === '/backup/export' && req.method === 'GET') {
            const cloned = JSON.parse(JSON.stringify(nvrConfig));
            if (cloned.gdrive) { cloned.gdrive.clientSecret = ''; cloned.gdrive.refreshToken = ''; }
            if (cloned.storage && cloned.storage.smb) { cloned.storage.smb.password = ''; }
            if (cloned.notify) { cloned.notify.botToken = ''; }
            const safeExport = { ...cloned, exportedAt: getVnNowParts().fullStr };
            const buf = Buffer.from(JSON.stringify(safeExport, null, 2), 'utf8');
            res.writeHead(200, {
                'Content-Type': 'application/json',
                'Cache-Control': 'no-store',
                'Content-Disposition': `attachment; filename="tbv_nvr_backup_${getVnNowParts().dateIso}.json"`,
                'Content-Length': buf.length
            });
            return res.end(buf);
        }

        if (p === '/backup/import' && req.method === 'POST') {
            const b = await readBodyJson(req);
            if (!b || !Array.isArray(b.cameras)) {
                return sendJson(res, { success: false, message: 'File cấu hình không hợp lệ!' }, 400);
            }
            if (b.storage && b.storage.localPath !== undefined && String(b.storage.localPath).trim() !== '') {
                const impLocal = path.resolve(String(b.storage.localPath).trim());
                if (!isAllowedLocalStoragePath(impLocal)) {
                    return sendJson(res, { success: false, message: 'Đường dẫn storage.localPath trong file backup phải nằm trong /media/, /share/ hoặc /mnt/!' }, 400);
                }
                b.storage.localPath = impLocal;
            }
            for (const c of b.cameras) {
                if (!c || (c.id && !/^[a-zA-Z0-9_-]{1,64}$/.test(String(c.id)))) {
                    return sendJson(res, { success: false, message: 'ID camera trong file backup không hợp lệ!' }, 400);
                }
                if (!isValidRtspUrl(c.rtspMain) || (c.rtspSub && !isValidRtspUrl(c.rtspSub))) {
                    return sendJson(res, { success: false, message: 'URL camera trong file backup phải bắt đầu bằng rtsp:// hoặc rtsps://' }, 400);
                }
            }
            const def = defaultConfig();
            const prev = nvrConfig;
            const inSmb = (b.storage && b.storage.smb) || {};
            const inGd = b.gdrive || {};
            const inNf = b.notify || {};
            nvrConfig = {
                cameras: b.cameras,
                storage: {
                    ...def.storage,
                    ...(b.storage || {}),
                    smb: {
                        ...def.storage.smb,
                        ...inSmb,
                        password: (inSmb.password !== undefined && String(inSmb.password).trim() !== '') ? String(inSmb.password) : (prev.storage?.smb?.password || '')
                    }
                },
                gdrive: {
                    ...def.gdrive,
                    ...inGd,
                    clientSecret: (inGd.clientSecret !== undefined && String(inGd.clientSecret).trim() !== '') ? String(inGd.clientSecret) : (prev.gdrive?.clientSecret || ''),
                    refreshToken: (inGd.refreshToken !== undefined && String(inGd.refreshToken).trim() !== '') ? String(inGd.refreshToken) : (prev.gdrive?.refreshToken || '')
                },
                notify: {
                    ...def.notify,
                    ...inNf,
                    botToken: (inNf.botToken !== undefined && String(inNf.botToken).trim() !== '') ? String(inNf.botToken) : (prev.notify?.botToken || '')
                },
                ai: { ...def.ai, ...(b.ai || {}) }
            };
            saveConfig();
            await syncAllCamerasToGo2rtc();
            reconcileAllRecorders();
            reconcileAiWorker();
            addAudit('system', `Khôi phục cấu hình (${nvrConfig.cameras.length} camera)`, clientIp);
            return sendJson(res, { success: true, message: `✅ Đã nhập thành công ${nvrConfig.cameras.length} camera!` });
        }

        sendJson(res, { success: false, message: 'Endpoint NVR không tồn tại!' }, 404);
    } catch (err) {
        console.error('[TBV-NVR] Error:', err);
        if (!res.headersSent) sendJson(res, { success: false, message: err.message || 'Lỗi nội bộ TBV NVR' }, 500);
    }
});

server.listen(NVR_PORT, NVR_BIND_HOST, () => {
    console.log(`🎥 TBV NVR AI v3.0.2 (GPU VAAPI=${isVaapiAvailable() ? 'ON' : 'OFF'}) đang chạy tại ${NVR_BIND_HOST}:${NVR_PORT}`);
    addAudit('system', `Khởi động TBV NVR AI v3.0.2 (GPU VAAPI=${isVaapiAvailable() ? 'BẬT' : 'KHÔNG'})`);
    setTimeout(async () => {
        await probeExternalDiskHealth(true);
        if (isLocalMountMode() && isExternalMountAvailable()) refreshLocalStatsCache(true).catch(() => {});
        await syncAllCamerasToGo2rtc();
        reconcileAllRecorders();
        reconcileAiWorker();
        pumpDriveQueue();
    }, 3000);
});

let _shuttingDown = false;
function gracefulShutdown() {
    if (_shuttingDown) return;
    _shuttingDown = true;
    stopAiWorker();
    for (const id of Object.keys(camRuntime)) stopCameraRecorder(id);
    for (const id of Object.keys(liveHlsWorkers)) stopLiveHls(id);
    try { if (driveIndexDirty) writeJsonAtomic(DRIVE_INDEX_FILE, driveIndex, false, 0o600); } catch (_) {}
    try { if (smbIndexDirty) writeJsonAtomic(SMB_INDEX_FILE, smbIndex, false, 0o600); } catch (_) {}
    setTimeout(() => process.exit(0), 3500).unref();
}
process.on('SIGTERM', gracefulShutdown);
process.on('SIGINT', gracefulShutdown);
