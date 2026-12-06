# TBV Media v2.0.0 — Hướng dẫn sử dụng

**TBV Media** là phiên bản hợp nhất chính thức thay thế cho TBV Music, chạy mượt cả dưới dạng **Home Assistant Add-on** lẫn **Server độc lập** (LXC/Linux).

## Tính năng nổi bật
- **YouTube không quảng cáo (Nhạc & Video)**: Tự động mux luồng DASH H.264/AAC cho PC & Tivi Sony, tự chuyển sang Apple HLS mượt cho iPhone/iPad (HA App).
- **Hỗ trợ nhiều nguồn NAS cùng lúc**: Gắn đồng thời thư mục cục bộ (`/media` hoặc `/mnt/Nas`) và nhiều máy chủ NAS SMB khác nhau, phát được cả **nhạc lossless** (FLAC, WAV, MP3, M4A...) lẫn **phim/video** (MP4, MKV, WEBM...).
- **Quản lý Loa & Tivi**: Tự nhận toàn bộ `media_player.*` từ Home Assistant (Tivi Sony, Google Home, Loa Bluetooth, Loa 3.5mm, Cả 2 loa) và cho phép ẩn/hiện gọn gàng trong mục **Cài đặt**.
- **Radio VOV & Tiện ích**: 5 kênh VOV trực tiếp, Hàng chờ, Yêu thích, Hẹn giờ tắt nhạc, PiP và tự cập nhật `yt-dlp` 1 chạm.
