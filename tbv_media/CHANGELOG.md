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
