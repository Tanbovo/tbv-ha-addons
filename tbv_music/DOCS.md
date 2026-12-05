# TBV Music — Trình phát YouTube, Nhạc NAS & Radio cho Home Assistant

**TBV Music** là Add-on gọn nhẹ, chạy trực tiếp trong giao diện Home Assistant (Ingress), giúp tìm kiếm và phát nhạc/video YouTube không quảng cáo, duyệt kho nhạc Lossless/MP3 trên NAS (SMB) và nghe đài Radio VOV ra loa Bluetooth, loa dây 3.5mm và Tivi.

## Tính năng nổi bật
- **YouTube không quảng cáo, không cần Cookie:** Tìm bài hát, ca sĩ hoặc dán link YouTube trực tiếp; tự hiển thị danh sách video nổi bật theo 7 chủ đề (**Thịnh hành, Âm nhạc, Bolero, Remix, Giải trí, Tin tức, Công nghệ**) kèm nút tải thêm.
- **Hai chế độ Nghe & Xem:** Nút **▶ Nghe** đẩy luồng âm thanh sạch ra loa (tắt màn hình điện thoại nhạc vẫn phát liên tục); nút **📺 Xem** mở trình phát video MP4 trực tiếp (hỗ trợ PiP) hoặc bắn video sang Tivi Google Cast.
- **Kho Nhạc NAS (SMB) tích hợp sẵn:** Duyệt thư mục, phát từng bài hoặc **Phát cả thư mục** (`.mp3`, `.flac`, `.wav`, `.m4a`, `.ogg`) từ máy chủ NAS mà không cần cài thêm Music Assistant; có bảng cài đặt & kiểm tra kết nối trực tiếp trong giao diện.
- **Điều khiển loa thông minh:**
  - Tự động **dừng loa cũ** khi chuyển sang loa khác.
  - Hỗ trợ chế độ **`🎶 Cả 2 loa (BLE + 3.5mm)`** phát đồng thời cùng 1 bài hát và chỉnh âm lượng chung.
  - Tự động chuyển bài tiếp theo trong hàng chờ, lưu bài yêu thích và hẹn giờ tự tắt nhạc.
- **Radio VOV trực tiếp:** Tích hợp sẵn VOV1, VOV2, VOV3, VOV Giao thông Hà Nội và TP.HCM.

## Hướng dẫn cấu hình
Vào tab **Cấu hình (Configuration)** của Add-on:

| Tùy chọn | Mô tả |
| :--- | :--- |
| `lan_ip` | Địa chỉ IP LAN của Home Assistant (để trống để tự động dò qua Supervisor). |
| `mpd_35_host` / `mpd_35_port` | Địa chỉ IP và cổng MPD của loa dây 3.5mm (mặc định `10.0.1.10:6600`). |
| `mpd_bt_host` / `mpd_bt_port` | Hostname và cổng MPD của loa Bluetooth (mặc định `d4261985-bluetooth-audio-manager:6600`). |
| `audio_bitrate` | Chất lượng âm thanh MP3 relay (khuyên dùng `192k` hoặc `320k`). |
| `smb_host`, `smb_share`, `smb_subfolder` | Thông tin ổ NAS chia sẻ nhạc (có thể chỉnh và kiểm tra trực tiếp trong tab **📂 Nhạc NAS → ⚙️** mà không cần khởi động lại). |

## Mẹo sử dụng
- Nếu YouTube thay đổi thuật toán khiến tìm kiếm hoặc phát bị lỗi, bấm nút **🔄** ở góc trên bên phải giao diện **TBV Music** để tự động cập nhật `yt-dlp` bản mới nhất.
- Nên bật **Bắt đầu khi khởi động** và **Hiện trong thanh bên** để mở nhanh từ điện thoại.
