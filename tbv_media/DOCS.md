# TBV Media v2.5.0 — Hướng dẫn sử dụng

**TBV Media** là trung tâm giải trí hợp nhất chạy mượt cả dưới dạng **Home Assistant Add-on** (Ingress) lẫn **Server độc lập** (Linux/LXC).

## Tính năng nổi bật
- **YouTube không quảng cáo (Nhạc & Video — chống lỗi 403)**: Tích hợp sẵn `yt-dlp[default]`, `deno` và máy chủ PO Token **`bgutil-pot`** chạy cục bộ (`127.0.0.1:4416`), hỗ trợ tăng tốc phần cứng **Intel VAAPI** (`video: true`), tự động chọn luồng DASH/HLS/Progressive mượt cho PC, Android, iPhone/iPad (Apple HLS) và Tivi.
- **Trình phát Video nội tuyến kiểu YouTube & Chạy nền**: Phát video ngay tại khung Player trên cùng (`#heroVideoWrap`), tự ngắt nhạc nền chống chồng tiếng, hỗ trợ chạy nền và điều khiển ngoài màn hình khóa (`MediaSession` / AirPlay / Google Cast).
- **Nhạc Lossless nguyên bản & Kho NAS đa nguồn + Ảnh bìa**: Gắn đồng thời thư mục `/media` cục bộ và nhiều máy chủ NAS SMB. Phát trực tiếp 100% nguyên bản (`.wav`, `.flac`, `.m4a`, `.mp3` qua HTTP 206 Range); tự giải mã tạm sang **WAV/FLAC Lossless 24-bit 2 kênh** cho DTS đa kênh, DSD (`.dsf`/`.dff`) hoặc định dạng lạ trong `/tmp/tbv_media_cache/` (không làm phình bản backup `/data` của Home Assistant) và tự trích xuất ảnh bìa album/thư mục/video.
- **Bộ chỉnh âm thanh chuyên nghiệp (Equalizer 10 dải + Preamp + True Bypass)**: 10 cần gạt tần số (31Hz → 16kHz), thanh **Preamp (-12 dB → +6 dB)**, 8 Preset, Auto-EQ theo từng đầu ra, Crossfade 2–8 giây và hỗ trợ xác thực **`eq_key` (`X-EQ-Token`)** khi điều khiển ALSA EQ trên máy chủ MPD từ xa (`mpd_35_host:6601`).
- **Lời bài hát đồng bộ & Karaoke toàn màn hình**: Đọc file `.lrc` cạnh bài hát, lời nhúng trong file hoặc tìm trực tuyến qua LRCLIB; chạm dòng để tua.
- **Quản lý Loa & Tivi + Radio VOV**: Tự nhận toàn bộ `media_player.*` từ Home Assistant, 5 kênh VOV trực tiếp, Hàng chờ, Yêu thích, Hẹn giờ tắt nhạc, Tìm kiếm giọng nói (`🎙️`) và cập nhật `yt-dlp` 1 chạm.

## Cấu hình tùy chọn (`Configuration`)
- `lan_ip`: IP LAN của máy chủ Home Assistant (để trống để tự nhận).
- `mpd_35_host` / `mpd_35_port`: Máy chủ MPD Loa 3.5mm (tùy chọn).
- `mpd_bt_host` / `mpd_bt_port`: Máy chủ MPD Loa Bluetooth (tùy chọn).
- `eq_key`: Khóa bảo mật `X-EQ-Token` (tùy chọn, dùng khi máy chủ `mpd_35_host:6601` bật xác thực ALSA EQ).
- `audio_bitrate`: Chất lượng MP3 stream YouTube/Radio (mặc định `192k`).
- `smb_host`, `smb_share`, `smb_subfolder`, `smb_user`, `smb_pass`: Nguồn NAS SMB mặc định (có thể thêm nhiều nguồn khác trực tiếp trong tab **Cài đặt**).
