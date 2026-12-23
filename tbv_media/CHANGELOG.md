## 2.6.0
- **Truyền hình Tivi (IPTV / M3U) hợp nhất cùng Radio**: Gộp tab **TV & Radio**, hỗ trợ phát HLS/M3U8 trực tiếp qua proxy an toàn (0% FFmpeg), tự động gộp kênh trùng từ nhiều nguồn M3U và chuyển luồng dự phòng tự động.
- **Tự động rò luồng ngầm 24/7**: Tự kiểm tra trạng thái sống/chết của kênh mỗi 10 phút, hiển thị tỷ lệ luồng (`1/1`, `1/2`, `0/1`), tự khóa mờ kênh chết và lọc nhanh `Tất cả / Online / Offline`.
- **Tùy chỉnh & kéo-thả sắp xếp theo từng tài khoản**: Mỗi tài khoản tự tạo/đổi tên/xóa nhóm, đổi tên kênh, giữ 3 giây để kéo thả đổi vị trí kênh (kiểu màn hình chính iPhone) và đồng bộ trên mọi thiết bị.
- **Thiết kế lại tab Cài đặt siêu gọn & Tăng tốc 9x**: Nén Gzip (chạy trong luồng nền) + cache gộp danh sách kênh (chạy mượt với >10.000 kênh), ghim cứng thanh tìm kiếm có Micro giọng nói, và gia cố bảo mật SSRF/redirect + rate-limit.

## 2.5.2
- Added Audio-only HLS (`/stream/hls-audio/{vid}/index.m3u8`) for iOS Safari with Range-chunked ffmpeg piping and upstream 200-OK guard.
- Set Audio HLS segments to 6s (`min_segs=2`), injected `#EXT-X-START:TIME-OFFSET=0.0,PRECISE=YES`, and restored default MPEG-TS PCR buffering.
- Added HA Add-on `/tmp` cache protection: pre-created `/tmp/tbv_media_cache/hls_audio`, capped retained audio HLS jobs to 2 on HA Add-on, and added 60s periodic cleanup preserving the active track.
- Added iOS start-at-0:00 guard (with `readyState` check and manual-seek cancellation) plus updated Lock Screen Media Session controls (`prev`/`next`, `seekto`, throttled `setPositionState`).

## 2.5.1

- Phat nhac YouTube M4A truc tiep (HTTP 206 Range) muot tren iOS/Safari & giu user-gesture.
- Them prefetch 2 worker + co che cat ngang (preempt) uu tien bai nguoi dung vua bam.
- Them Lich su nghe/xem 30 ngay (tach theo user, loc theo ngay, tim kiem, xoa) va gop Cho/Thich thanh Thu vien.
- Nang TTL cache 60 phut, tu don cache chong phinh RAM, validate YouTube ID ca audio/video/HLS, dong nhat bgutil-pot/cache/eq_key va doi ten static/tbv-media.html.

## 2.5.0
- **Chống lỗi 403 YouTube toàn diện (`bgutil-pot` + `deno`)**: Tích hợp sẵn máy chủ PO Token `bgutil-pot` (`127.0.0.1:4416`), `deno` (hỗ trợ đa kiến trúc `amd64` & `aarch64`) và `yt-dlp[default]` cùng `bgutil-ytdlp-pot-provider` ngay trong Add-on; bổ sung chiến lược `mweb,web` + fallback pipe an toàn và bật tăng tốc phần cứng **Intel VAAPI** (`video: true`).
- **Trình phát Video nội tuyến & Chạy nền ổn định**: Nâng cấp khung phát video nội tuyến full-bleed trên đầu trang (`#heroVideoWrap`) chống chồng tiếng giữa audio và video; giữ nhạc chạy nền ổn định (bỏ tự pause ở `pagehide`), đồng bộ `MediaSession` màn hình khóa và hỗ trợ bộ gõ tiếng Việt IME (`!isComposing`) cho cả 3 ô tìm kiếm.
- **Ảnh bìa NAS & Tối ưu bộ đệm chuẩn HA**: Tự động hiển thị ảnh bìa thư mục/album/video cho kho NAS cục bộ (`/api/nas/art`); tự động đẩy toàn bộ bộ đệm tạm (`art`, `hls`, `transcode`) sang `/tmp/tbv_media_cache/` khi không có `/mnt/Nas` (không làm phình bản backup `/data` của Home Assistant).
- **Bảo mật & Ổn định**: Xác thực chặt ID video YouTube (`^[A-Za-z0-9_-]{11}$`) trước khi gọi `yt-dlp`, hỗ trợ `HEAD` + chuẩn hóa HTTP `416 Range Not Satisfiable`, thêm tùy chọn `eq_key` (`X-EQ-Token`) cho cầu nối ALSA EQ từ xa, và bổ sung `run.sh` tắt gọn cả `app.py` lẫn `bgutil-pot` khi dừng Add-on.

## 2.4.1
- Nâng cấp nút **Tìm kiếm bằng giọng nói (`🎙️`)**: hiện chữ trực tiếp vào ô tìm kiếm khi đang nói, tự ngắt sau 6.5 giây hoặc bấm lại để dừng & tìm ngay, hiển thị rõ gợi ý nếu iPhone chưa bật Đọc chính tả.

## 2.4.0
- Tích hợp cầu nối phần cứng **Android Native (`TBV_Smart.apk` v2.0)**: Quét & chiếu Karaoke/Nhạc lên TV Wi-Fi (Google Cast / Android TV không cần HA), Quét & kết nối Loa Bluetooth, phát nhạc chạy nền và điều khiển ngoài màn hình khóa.
- Bổ sung hệ thống **Signed Cast Stream Token** (`/api/cast-token` + `/cast-stream/<token>/`) giúp TV nhà khách phát mượt luồng video/nhạc qua Nginx.
- Thêm nút **AirPlay 1 chạm (`📡`)** cho iPhone/iPad Safari (chiếu TV AirPlay 2 & chọn loa Bluetooth đã ghép đôi).
- Thêm nút **Tìm kiếm bằng giọng nói (`🎙️`)** hoạt động trên cả iPhone Safari lẫn app Android.

## 2.3.4

- **Tối ưu giao diện điện thoại**: Chuyển nút lời bài hát `🎤` lên dưới đĩa nhạc xoay (ngang hàng thanh thời gian) để thanh âm lượng dài rộng, dễ kéo hơn trên màn hình điện thoại; tránh cắt chữ thẻ chất lượng âm thanh.

## 2.3.3

- **Cố định trình phát nhạc & thanh điều khiển trên cùng (Fixed App Shell)**: Khung phát nhạc, thanh tìm kiếm, nút `⬅ Lùi` / `▶ Phát hết` ở Kho NAS và tiêu đề mọi tab luôn đứng cố định; khi vuốt chỉ cuộn riêng phần danh sách bài hát/video bên dưới (cả trên PC, Home Assistant và điện thoại).

## 2.3.2

- **Sửa lỗi không bấm mở được thư mục NAS có dấu nháy đơn (`'`)** (như `The soong's sisters`): Mã hóa đường dẫn bằng `encodeURIComponent` cho cả nút mở thư mục và nút Lùi.

## 2.3.1

- **Sửa lỗi Crossfade tự nhảy về Tắt & hỗ trợ luôn cho Loa 3.5mm (MPD)**: Lưu trạng thái Crossfade đồng bộ trên máy chủ (`/api/crossfade`), tự động áp dụng lệnh `crossfade` trực tiếp sang MPD 3.5mm (hoạt động độc lập kể cả khi tắt EQ) và sửa lỗi khởi tạo biến JS sớm.

## 2.3.0

- **Lời bài hát đồng bộ (Synced Lyrics `.lrc` + LRCLIB) & Chế độ Karaoke toàn màn hình**: Tự đọc file `.lrc` cạnh bài hát, lời nhúng trong file, hoặc tự tìm miễn phí trên LRCLIB; chữ chạy theo nhạc, chạm dòng để tua, hỗ trợ phóng toàn màn hình Karaoke và ô tìm lại tên bài.
- **Auto-EQ riêng theo từng đầu ra**: Tự động nhớ cấu hình EQ riêng cho từng loa (Trình duyệt / Loa 3.5mm-DAC / Loa HA) khi chuyển đầu ra.
- **Crossfade (chuyển bài êm 2–8 giây)** trên trình phát web.

## 2.2.6

- **Nhận diện & hiển thị chuẩn Hi-Res Audio (24-bit / 32-bit / 32-bit Float / DSD64-128-256 / DTS / Lossless)**: Tự động quét chính xác độ sâu bit, tần số lấy mẫu và gắn nhãn màu vàng **HI-RES** ngay trên thanh phát nhạc.
- **Hỗ trợ thêm định dạng Hi-Res**: Mở rộng quét file `.dsf`, `.dff` (DSD), `.ape`, `.wv`, `.aiff`/`.aif`.
- **Giải mã FFmpeg Hi-Res 24-bit**: Khi giải mã DSD hoặc file 24-bit/32-bit đa kênh/lạ sang WAV cache, tự động giữ chuẩn **24-bit (`pcm_s24le`)** (DSD xuất 24-bit/88.2 kHz) thay vì hạ về 16-bit.

## 2.2.5
- **Thêm thanh Âm lượng tổng EQ (Preamp -12 dB đến +6 dB):** Tự động cân bằng mức âm lượng (-2 đến -4 dB cho các Preset tăng Bass/Vocal/Rock) giúp bật EQ không bị tăng âm lượng đột ngột hay vỡ tiếng trên cả Điện thoại lẫn Loa 3.5mm.

## 2.2.4
- Ưu tiên điều khiển ALSA EQ trên máy chủ `mpd_35_host:6601` khi MPD chạy khác máy/container.

## 2.2.3
- **True Bypass 100% khi tắt Equalizer:**
  - **Loa 3.5mm (MPD):** Tự động ngắt ngõ ra `equal` và chuyển thẳng về `plughw:0,0` gốc khi tắt EQ (không đi qua bộ lọc `alsaequal` chút nào).
  - **Thiết bị này (Web Audio):** Tách nhánh Bypass đi thẳng từ nguồn ra loa khi tắt EQ (không qua `BiquadFilter` hay `DynamicsCompressor`).
- Tinh chỉnh Preset **Tăng Bass** êm gọn hơn, không bị ù rền.

## 2.2.2
- Sửa lỗi `NameError: aiohttp` khi LXC/Add-on gọi cầu nối ALSA EQ (`mpd_35_host:6601`) trên máy chủ.

## 2.2.1
- **Hỗ trợ điều khiển ALSA 10-Band EQ từ xa qua mạng LAN (`mpd_35_host:6601`):** Tự động kết nối bộ lọc Equalizer 10 dải tới máy chủ đang chạy MPD loa 3.5mm (như Proxmox Host) mà không cần chạy MPD chung container.

## 2.2.0
- **Bộ chỉnh âm thanh chuyên nghiệp (Equalizer 10 dải tần 31Hz–16kHz):**
  - Công tắc **Bật / Tắt EQ**, nút **Đặt lại 0 dB**, và **8 Preset thể loại nhạc** (*Mặc định, Bolero / Vocal, Tăng Bass, Acoustic, Pop, Rock, Jazz, Remix / EDM*) cùng **10 cần gạt dọc** tự chỉnh theo ý.
  - **Thiết bị này (Điện thoại / PC):** Xử lý âm thanh trực tiếp Realtime 0ms qua **Web Audio API** (kèm bộ chống vỡ tiếng DynamicsCompressor), áp dụng cho cả NAS, YouTube và Radio, tách riêng cho từng tài khoản khách.
  - **Loa 3.5mm (LXC 102):** Tích hợp điều khiển **ALSA 10-band EQ (`alsaequal`)** thời gian thực không ngắt bài, tự động nhận diện khi đã cài đặt.

## 2.1.1
- **Nhạc Lossless nguyên bản 100% (không nén sang MP3)**: Các file `.wav`, `.flac`, `.m4a`, `.mp3` 2 kênh chuẩn được phát trực tiếp bit-perfect qua HTTP 206 Range (0% CPU, giữ nguyên chất lượng gốc).
- **Giải mã Lossless tự động cho DTS 5.1/6.1 & đa kênh**: Chỉ khi gặp file DTS 5.1/6.1 hoặc định dạng lạ (`.ape`, `.dsf`...) mới tự động giải mã 1 lần sang **WAV/FLAC Lossless 2 kênh** trong bộ nhớ đệm tạm (`/tmp/tbv_media_cache/`, tự dọn giữ tối đa 6 bài), không đụng vào file gốc trên NAS.
- **Sửa lỗi tua bài bị nhảy về 0:00**: Dùng route đuôi thật (`/stream/nas.wav`, `/stream/nas.flac`, `/stream/nas.m4a`) giúp MPD & điện thoại tua chính xác tuyệt đối, kết hợp khóa chống giật thanh tiến trình (`seekLockUntil`).

## 2.1.0
- Sửa dứt điểm lỗi lặp lại ở phút 1:30 trên iPhone/Safari khi phát nhạc DTS 5.1/6.1 hoặc WAV/FLAC bằng cơ chế tự động giải mã đệm tạm (`/tmp/tbv_media_cache`) hỗ trợ đầy đủ HTTP Range — giữ nguyên 100% file gốc trên NAS.
- Phát trực tiếp chuẩn Lossless (WAV/FLAC 2 kênh) không chuyển mã khi chọn Loa 3.5mm (MPD).
- Bổ sung tua bài trực tiếp trên thanh thời gian và nút tua nhanh `-10s` / `+10s` cho cả Loa 3.5mm (MPD), Home Assistant và loa điện thoại.

## 2.0.9
- Sửa lỗi đọc nhầm ảnh bìa (MJPEG/600p/800p) của file WAV/MP3 trong ffprobe; hiển thị đúng thông số âm thanh gốc cho NAS, YouTube và Radio.
- Thu gọn các mục 1, 2, 3, 4 trong tab Cài đặt thành dạng xổ xuống (Accordion); hiện trạng thái & đồng hồ đếm ngược thời gian còn lại cho Hẹn giờ tắt nhạc.
- Hỗ trợ bấm ❤️ Yêu thích cho cả bài hát và phim trong Kho NAS.
- Thêm nút chuyển đổi hiển thị Danh sách / Lưới ngay trong tab ❤️ Yêu thích.

## 2.0.8
- Tự động đồng bộ chế độ nền Sáng / Tối / Theo máy cùng TBV Smart (`tbv_theme`), kèm nút chuyển nhanh trong tab Cài đặt.

## 2.0.7
- Hiển thị thông số chất lượng nhạc/video chi tiết (bit depth, kHz, bitrate, codec, độ phân giải) qua ffprobe.
- Gọn hóa Player Card: gộp nút Play/Pause thành 1 nút đỏ duy nhất cùng hàng Volume.
- Nâng cấp tab Kho NAS: dropdown chọn nguồn + thanh tìm kiếm toàn bộ kho (hỗ trợ không dấu), bỏ nút thừa.

# Changelog — TBV Media

## 2.0.6
- Hợp nhất **TBV Music** và **TBV Media** thành 1 ứng dụng chuẩn duy nhất (chạy được cả HA Add-on lẫn Server độc lập LXC/TBV Smart).
- Hỗ trợ thêm/xóa **nhiều nguồn NAS cùng lúc** (cả thư mục cục bộ lẫn NAS SMB), phát cả nhạc lossless lẫn phim/video.
- Hỗ trợ kết nối **Home Assistant (URL + Long-Lived Access Token)** khi chạy độc lập ngoài HA để điều khiển loa & chiếu video lên Tivi.
- Tích hợp phân quyền đa người dùng qua Nginx `auth_request` (cách ly tuyệt đối loa nhà với tài khoản khách).
