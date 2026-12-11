# TBV Media v2.2.5 — Hướng dẫn sử dụng

**TBV Media** là phiên bản hợp nhất chính thức thay thế cho TBV Music, chạy mượt cả dưới dạng **Home Assistant Add-on** lẫn **Server độc lập** (LXC/Linux).

## Tính năng nổi bật
- **YouTube không quảng cáo (Nhạc & Video)**: Tự động mux luồng DASH H.264/AAC cho PC & Tivi Sony, tự chuyển sang Apple HLS mượt cho iPhone/iPad (HA App).
- **Nhạc Lossless nguyên bản & Kho NAS đa nguồn**: Gắn đồng thời thư mục cục bộ (`/media` hoặc `/mnt/Nas`) và nhiều máy chủ NAS SMB. Phát trực tiếp 100% nguyên bản các file chuẩn (`.wav`, `.flac`, `.m4a`, `.mp3`); tự động giải mã tạm sang **WAV/FLAC Lossless 2 kênh** cho các file đa kênh (DTS 5.1/6.1/7.1) hoặc định dạng lạ (`.ape`, `.dsf`...) mà không đụng vào file gốc, hỗ trợ phát phim (MP4, MKV, WEBM...).
- **Tua bài chuẩn xác**: Chạm/kéo trực tiếp trên thanh thời gian hoặc bấm nút `-10s` / `+10s`, hỗ trợ mượt trên cả Điện thoại, Loa 3.5mm (MPD) lẫn Home Assistant.
- **Bộ chỉnh âm thanh chuyên nghiệp (Equalizer 10 dải + Preamp + True Bypass)**: 10 cần gạt tần số (31Hz → 16kHz), thanh **Âm lượng tổng EQ (Preamp -12 dB → +6 dB)** chống vỡ tiếng, 8 thể loại nhạc dựng sẵn (*Mặc định, Bolero / Vocal, Tăng Bass, Acoustic, Pop, Rock, Jazz, Remix / EDM*) và chế độ **True Bypass 100%** khi tắt EQ.
- **Quản lý Loa & Tivi**: Tự nhận toàn bộ `media_player.*` từ Home Assistant (Tivi Sony, Google Home, Loa Bluetooth, Loa 3.5mm, Cả 2 loa) và cho phép ẩn/hiện gọn gàng trong mục **Cài đặt**.
- **Radio VOV & Tiện ích**: 5 kênh VOV trực tiếp, Hàng chờ, Yêu thích, Hẹn giờ tắt nhạc, PiP và tự cập nhật `yt-dlp` 1 chạm.
